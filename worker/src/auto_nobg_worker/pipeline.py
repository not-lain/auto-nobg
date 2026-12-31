"""Run one job: ffmpeg decode child -> engine -> ffmpeg encode children."""

from __future__ import annotations

import contextlib
import logging
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import IO, Any, TypeVar

import numpy as np

from . import engines, models
from .devices import resolve_device, use_half
from .outputs import StagedOutput
from .protocol import PIX_FMT_CHANNELS, ErrorKind, JobSpec, OutputSpec, WorkerError

STDERR_TAIL = 4096
PROGRESS_INTERVAL_S = 0.1
# The protocol promises a `progress` at least every 15 s while loading, downloading
# and finalizing.
HEARTBEAT_S = 10.0
# A console Ctrl-C or a SIGINT to the worker's process group must not reach ffmpeg.
DETACHED: dict[str, Any] = (
    {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    if sys.platform == "win32"
    else {"start_new_session": True}
)
log = logging.getLogger(__name__)

Notify = Callable[[str, dict[str, Any]], None]
Refine = Callable[[np.ndarray, np.ndarray], np.ndarray]
T = TypeVar("T")


class CancelToken:
    """A cancel flag that runs the job's cleanup on the cancelling thread.

    The job thread may be inside a long inference batch, and the app may kill the worker
    before that returns, so partial outputs cannot wait for it.
    """

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._cleanup: Callable[[], None] | None = None

    def cancel(self) -> None:
        with self._lock:
            self._event.set()
            if self._cleanup:
                self._cleanup()

    def on_cancel(self, cleanup: Callable[[], None]) -> None:
        """`cleanup` must be safe to run more than once."""
        with self._lock:
            self._cleanup = cleanup
            if self._event.is_set():
                cleanup()

    def commit(self) -> None:
        """The outputs are complete: from here on a cancel must leave them alone."""
        with self._lock:
            self.check()
            self._cleanup = None

    def check(self) -> None:
        if self._event.is_set():
            raise cancelled()


def cancelled() -> WorkerError:
    return WorkerError(ErrorKind.CANCELLED, "job cancelled")


class Progress:
    """Sends `progress` at most 10 times a second, plus whatever is forced.

    Inside `heartbeat()` the latest values are sent again every `HEARTBEAT_S`.
    """

    def __init__(self, notify: Notify, job_id: str) -> None:
        self._notify = notify
        self._job_id = job_id
        self._lock = threading.Lock()
        self._last = float("-inf")
        self._latest: dict[str, Any] = {}

    def __call__(
        self,
        stage: str,
        done: int,
        total: int | None,
        fps: float | None = None,
        force: bool = False,
    ) -> None:
        with self._lock:
            self._latest = self._params(stage, done, total, fps)
            now = time.monotonic()
            if not force and now - self._last < PROGRESS_INTERVAL_S:
                return
            self._last = now
            self._notify("progress", self._latest)

    def _params(
        self, stage: str, done: int, total: int | None, fps: float | None
    ) -> dict[str, Any]:
        return {"job_id": self._job_id, "stage": stage, "done": done, "total": total, "fps": fps}

    @contextlib.contextmanager
    def heartbeat(self, stage: str) -> Iterator[None]:
        """Keep the app's stall watchdog fed through a step that reports nothing.

        Sends nothing by itself before `HEARTBEAT_S`, so a request that is refused at once
        gets only its error. `stage` is what a beat says until the first report.
        """
        with self._lock:
            self._latest = self._params(stage, 0, None, None)
        stop = threading.Event()

        def beat() -> None:
            while not stop.wait(HEARTBEAT_S):
                with self._lock:
                    self._notify("progress", self._latest)

        thread = threading.Thread(target=beat, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()


def _kill_tree(proc: subprocess.Popen[Any]) -> None:
    """Kill `proc` and, on Windows, what it started.

    Chocolatey and Scoop install `ffmpeg.exe` as a shim that runs the real ffmpeg as a
    child. Killing only the shim leaves that child running and holding the output files.
    """
    if sys.platform == "win32" and proc.poll() is None:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=10,
                check=False,
            )
    with contextlib.suppress(OSError):
        proc.kill()


class _Child:
    def __init__(self, argv: tuple[str, ...], stdin: int, stdout: int) -> None:
        self.name = argv[0]
        # Closed by `close`, which outlives this scope.
        self._stderr: IO[bytes] = tempfile.TemporaryFile()  # noqa: SIM115
        try:
            self.proc = subprocess.Popen(
                argv, stdin=stdin, stdout=stdout, stderr=self._stderr, **DETACHED
            )
        except OSError as exc:
            self._stderr.close()
            raise WorkerError(
                ErrorKind.FFMPEG_FAILED, f"cannot start {self.name}: {exc}", str(exc)
            ) from exc

    def kill(self) -> None:
        """Kill and wait, so that Windows lets go of the child's files."""
        _kill_tree(self.proc)
        self.proc.wait()

    def failure(self, what: str) -> WorkerError:
        self.kill()
        size = self._stderr.seek(0, 2)
        self._stderr.seek(max(0, size - STDERR_TAIL))
        tail = self._stderr.read().decode("utf-8", "replace")
        return WorkerError(ErrorKind.FFMPEG_FAILED, what, tail)

    def close(self) -> None:
        if self.proc.poll() is None:
            _kill_tree(self.proc)
        for pipe in (self.proc.stdin, self.proc.stdout):
            if pipe:
                with contextlib.suppress(OSError):
                    pipe.close()
        self.proc.wait()
        self._stderr.close()


class _Job:
    """The children and files of one job, and how to keep or throw them away."""

    def __init__(self) -> None:
        self.children: list[_Child] = []
        self._outputs: list[StagedOutput] = []
        self._folders: list[Path] = []
        self._lock = threading.Lock()

    def add_output(self, spec: OutputSpec) -> None:
        output = StagedOutput(spec)
        folder = output.folder
        created = [f for f in (folder, *folder.parents) if not f.exists()]
        if output.staging_folder and output.staging_folder not in created:
            created.append(output.staging_folder)
        folder.mkdir(parents=True, exist_ok=True)
        output.prepare()
        with self._lock:
            self._folders += created
            self._outputs.append(output)

    def commit(self) -> None:
        for output in self._outputs:
            output.commit()

    def discard(self) -> None:
        """Stop the children, then delete what they staged. Safe to repeat, from any thread."""
        with self._lock:
            for child in list(self.children):
                child.kill()
            for output in self._outputs:
                output.discard()
            # Deepest first. rmdir refuses a folder that holds anything else.
            for folder in sorted(self._folders, key=lambda f: len(f.parts), reverse=True):
                with contextlib.suppress(OSError):
                    folder.rmdir()


def _read_frames(stream: IO[bytes], frame_size: int, count: int) -> bytes:
    """Read up to `count` frames. Short only at end of stream."""
    data = stream.read(frame_size * count)
    if len(data) % frame_size:
        raise WorkerError(ErrorKind.FFMPEG_FAILED, "decoder ended in the middle of a frame")
    return data


def _smooth(
    mattes: np.ndarray, weight: float, state: np.ndarray | None
) -> tuple[np.ndarray, np.ndarray]:
    """EMA over time. `state` is the unrounded previous matte, None before the first frame."""
    out = np.empty_like(mattes)
    current = mattes[0].astype(np.float32) if state is None else state
    for i, raw in enumerate(mattes):
        if state is not None or i:
            current = (1 - weight) * raw.astype(np.float32) + weight * current
        out[i] = np.rint(current)
    return out, current


def process(
    spec: JobSpec,
    engine: engines.Engine,
    refine: Refine | None,
    cancel: CancelToken,
    progress: Progress,
) -> int:
    """Stream every frame through `engine`. Returns the frame count. Cleans up on failure."""
    frame_size = spec.width * spec.height * 3
    job = _Job()
    try:
        cancel.on_cancel(job.discard)
        cancel.check()
        decoder = _Child(spec.decode_argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
        job.children.append(decoder)
        encoders: list[tuple[OutputSpec, _Child]] = []
        for output in spec.outputs:
            job.add_output(output)
            child = _Child(output.encode_argv, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
            job.children.append(child)
            encoders.append((output, child))
        # A cancel that landed while these were starting missed some of them.
        cancel.check()

        assert decoder.proc.stdout is not None
        done = 0
        previous = None
        started = time.monotonic()
        progress("infer", 0, spec.frames)
        while True:
            data = _read_frames(decoder.proc.stdout, frame_size, spec.batch_size)
            cancel.check()
            if not data:
                break
            frames = np.frombuffer(data, np.uint8).reshape(-1, spec.height, spec.width, 3)
            mattes = engine.alpha(frames)
            if spec.temporal_smooth:
                mattes, previous = _smooth(mattes, spec.temporal_smooth, previous)
            rgba = None
            if any(o.pix_fmt == "rgba" for o in spec.outputs):
                colors = refine(frames, mattes) if refine else frames
                rgba = np.concatenate([colors, mattes[..., None]], axis=-1)
            for output, child in encoders:
                pixels = rgba if PIX_FMT_CHANNELS[output.pix_fmt] == 4 else mattes
                assert pixels is not None and child.proc.stdin is not None
                try:
                    child.proc.stdin.write(pixels.tobytes())
                except OSError as exc:
                    cancel.check()
                    raise child.failure(f"encoder for {output.path} stopped early") from exc
            done += len(frames)
            progress("infer", done, spec.frames, round(done / (time.monotonic() - started), 2))

        if decoder.proc.wait() != 0:
            cancel.check()
            raise decoder.failure("decoder failed")
        if not done:
            raise decoder.failure("decoder produced no frames")
        with progress.heartbeat("finalize"):
            progress("finalize", done, done, force=True)
            for _, child in encoders:
                assert child.proc.stdin is not None
                # A dead encoder can make the flush fail. Its exit code reports that below.
                with contextlib.suppress(OSError):
                    child.proc.stdin.close()
            for output, child in encoders:
                if child.proc.wait() != 0:
                    cancel.check()
                    raise child.failure(f"encoder for {output.path} failed")
            cancel.commit()
            job.commit()
        return done
    except BaseException as exc:
        job.discard()
        # A killed child surfaces as a pipe or decoder error. The cancel is the real cause.
        if isinstance(exc, Exception):
            cancel.check()
        raise
    finally:
        for child in job.children:
            child.close()


def _refiner(device: str) -> Refine:
    import torch
    from nobg.utils import refine_foreground

    def refine(frames: np.ndarray, mattes: np.ndarray) -> np.ndarray:
        image = torch.from_numpy(frames.copy()).to(device).permute(0, 3, 1, 2).float() / 255
        alpha = torch.from_numpy(mattes).to(device).unsqueeze(1).float() / 255
        foreground = refine_foreground(image, alpha)
        assert isinstance(foreground, torch.Tensor)
        return foreground.mul(255).round().byte().permute(0, 2, 3, 1).cpu().numpy()

    return refine


def download(
    model_id: str,
    fetch: Callable[[Callable[[int, int | None], None]], T],
    progress: Progress,
) -> T:
    """Run `fetch(on_progress)`, reporting its bytes as the `download` stage."""
    sent: list[int] = []

    def on_progress(done: int, total: int | None) -> None:
        force = not sent or done == total
        sent.append(done)
        progress("download", done, total, force=force)

    try:
        return fetch(on_progress)
    except Exception as exc:
        error = classify(exc, model_id)
        if isinstance(exc, OSError) and error.kind is ErrorKind.INTERNAL:
            error = WorkerError(ErrorKind.DOWNLOAD_FAILED, f"download failed: {exc}", error.detail)
        raise error from exc


def run_job(spec: JobSpec, cancel: CancelToken, notify: Notify) -> dict[str, Any]:
    """Load the model and process the job. Raises `WorkerError` only."""
    started = time.monotonic()
    progress = Progress(notify, spec.job_id)

    def warn(message: str) -> None:
        notify("log", {"level": "warn", "message": message})

    try:
        with progress.heartbeat("load_model"):
            model = models.get_model(spec.model_id)
            progress("load_model", 0, None, force=True)
            if not models.is_cached(model):
                progress("download", 0, None, force=True)
                download(spec.model_id, lambda report: models.download(model, report), progress)
                cancel.check()
                progress("load_model", 0, None, force=True)
            device = resolve_device(spec.device, warn)
            options = engines.EngineOptions(
                device=device,
                half=use_half(spec.half, device),
                batch_size=spec.batch_size,
                prompt=spec.prompt if model.prompts else None,
            )
            engine = engines.LOADERS[model.loader](model.hf_repo, options)
            cancel.check()
            refine = _refiner(device) if spec.refine_foreground else None
        frames = process(spec, engine, refine, cancel, progress)
    except Exception as exc:
        raise classify(exc, spec.model_id) from exc
    elapsed = time.monotonic() - started
    return {
        "job_id": spec.job_id,
        "frames": frames,
        "elapsed_s": round(elapsed, 3),
        "fps": round(frames / elapsed, 2),
        "outputs": [o.path for o in spec.outputs],
    }


def _causes(exc: BaseException) -> Iterator[BaseException]:
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__


def classify(exc: Exception, model_id: str) -> WorkerError:
    """Map any failure of a job or a download to a protocol error."""
    if isinstance(exc, WorkerError):
        return exc
    detail = "".join(traceback.format_exception(exc))
    for cause in _causes(exc):
        name = type(cause).__name__
        status = getattr(getattr(cause, "response", None), "status_code", None)
        # A missing repo also answers 401, so this has to come before the gated check.
        if name in ("RepositoryNotFoundError", "RemoteEntryNotFoundError"):
            return WorkerError(ErrorKind.MODEL_UNKNOWN, f"not found on the Hub: {cause}", detail)
        if name == "GatedRepoError" or status in (401, 403):
            repo = models.repo_of(model_id)
            message = (
                f"{repo} is gated. Accept the license at https://huggingface.co/{repo} "
                "and set HF_TOKEN."
            )
            return WorkerError(ErrorKind.MODEL_GATED, message, detail)
        if name == "OutOfMemoryError" or "out of memory" in str(cause).lower():
            return WorkerError(
                ErrorKind.OOM, "out of memory. Try batch_size 1, or the CPU device.", detail
            )
    for cause in _causes(exc):
        module = type(cause).__module__.split(".")[0]
        if module in ("httpx2", "requests", "huggingface_hub", "hf_xet") or isinstance(
            cause, ConnectionError
        ):
            return WorkerError(ErrorKind.DOWNLOAD_FAILED, f"download failed: {exc}", detail)
    return WorkerError(ErrorKind.INTERNAL, str(exc) or type(exc).__name__, detail)

import subprocess
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from conftest import FRAMES, HEIGHT, WIDTH, ffprobe, job_params, needs_ffmpeg, slow_decode

from auto_nobg_worker import engines, models, pipeline
from auto_nobg_worker.engines import FakeEngine
from auto_nobg_worker.protocol import ErrorKind, WorkerError, parse_job


def run(params, cancel=None, events=None):
    events = [] if events is None else events
    return pipeline.run_job(
        parse_job(params), cancel or pipeline.CancelToken(), lambda m, p: events.append((m, p))
    )


def rgba_frame(path: Path) -> np.ndarray:
    argv = ["ffmpeg", "-loglevel", "error", "-i", str(path), "-frames:v", "1"]
    argv += ["-f", "rawvideo", "-pix_fmt", "rgba", "pipe:1"]
    data = subprocess.run(argv, capture_output=True, check=True).stdout
    return np.frombuffer(data, np.uint8).reshape(HEIGHT, WIDTH, 4)


def test_fake_engine_thresholds_luma():
    frames = np.array([[[[0, 0, 0], [255, 255, 255]]]], dtype=np.uint8)
    assert FakeEngine().alpha(frames).tolist() == [[[0, 255]]]


def test_unknown_and_disallowed_models(monkeypatch):
    monkeypatch.delenv("AUTONOBG_ALLOW_FAKE")
    for model_id in ("fake", "nope"):
        with pytest.raises(WorkerError) as error:
            models.get_model(model_id)
        assert error.value.kind is ErrorKind.MODEL_UNKNOWN


@needs_ffmpeg
def test_end_to_end(clip, tmp_path):
    events = []
    params = job_params(clip, tmp_path / "out")
    result = run(params, events=events)

    assert result["frames"] == FRAMES
    mov, png, matte = result["outputs"]
    # Encoded as yuva444p10le. FFmpeg's ProRes 4444 decoder reports 12-bit from 8.0 on.
    assert ffprobe(mov)["pix_fmt"] in ("yuva444p10le", "yuva444p12le")
    assert ffprobe(mov)["codec_tag_string"] == "ap4h"
    assert int(ffprobe(mov)["nb_read_frames"]) == FRAMES
    assert int(ffprobe(matte)["nb_read_frames"]) == FRAMES
    pngs = sorted(Path(png).parent.glob("*.png"))
    assert len(pngs) == FRAMES
    assert ffprobe(pngs[0])["pix_fmt"] == "rgba"
    frame = rgba_frame(pngs[0])
    assert set(np.unique(frame[..., 3])) == {0, 255}
    assert np.array_equal(FakeEngine().alpha(frame[None, ..., :3])[0], frame[..., 3])

    progress = [p for method, p in events if method == "progress"]
    assert progress[0]["stage"] == "load_model"
    assert progress[-1] == {
        "job_id": "j1",
        "stage": "finalize",
        "done": FRAMES,
        "total": FRAMES,
        "fps": None,
    }


@needs_ffmpeg
def test_refine_and_smooth(clip, tmp_path):
    params = job_params(
        clip, tmp_path / "out", ("png",), refine_foreground=True, temporal_smooth=0.9, device="cpu"
    )
    result = run(params)
    pngs = sorted(Path(result["outputs"][0]).parent.glob("*.png"))
    assert len(pngs) == FRAMES
    # The clip moves, so smoothing leaves in-between values behind.
    assert len(np.unique(rgba_frame(pngs[-1])[..., 3])) > 2


@needs_ffmpeg
def test_cancel_mid_job_deletes_partials(clip, tmp_path):
    out = tmp_path / "out"
    params = job_params(clip, out)
    slow_decode(params)
    keep = out / "clip_nobg_png" / "notes.txt"
    keep.parent.mkdir(parents=True)
    keep.write_text("mine")
    cancel = pipeline.CancelToken()
    timers: list[threading.Timer] = []

    def notify(method, event):
        if method == "progress" and event["stage"] == "infer" and event["done"] and not timers:
            timers.append(threading.Timer(0.5, cancel.cancel))
            timers[0].start()

    with pytest.raises(WorkerError) as error:
        pipeline.run_job(parse_job(params), cancel, notify)
    assert error.value.kind is ErrorKind.CANCELLED
    assert [p for p in out.rglob("*") if p.is_file()] == [keep]


@needs_ffmpeg
def test_decoder_failure_keeps_existing_outputs(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    previous = out / "missing_nobg.mov"
    previous.write_bytes(b"previous run")
    with pytest.raises(WorkerError) as error:
        run(job_params(tmp_path / "missing.mp4", out, ("mov",)))
    assert error.value.kind is ErrorKind.FFMPEG_FAILED
    assert "missing.mp4" in error.value.detail
    assert previous.read_bytes() == b"previous run"


@needs_ffmpeg
def test_encoder_failure(clip, tmp_path):
    params = job_params(clip, tmp_path / "out", ("mov", "matte"))
    params["outputs"][1]["encode_argv"].insert(-1, "-no-such-option")
    with pytest.raises(WorkerError) as error:
        run(params)
    assert error.value.kind is ErrorKind.FFMPEG_FAILED
    assert "no-such-option" in error.value.detail
    assert not list((tmp_path / "out").glob("*.mov"))


@pytest.mark.parametrize(
    ("exc", "kind"),
    [
        (RuntimeError("CUDA out of memory. Tried to allocate 2 GiB"), ErrorKind.OOM),
        (RuntimeError("MPS backend out of memory"), ErrorKind.OOM),
        (ConnectionError("unreachable"), ErrorKind.DOWNLOAD_FAILED),
        (ValueError("boom"), ErrorKind.INTERNAL),
    ],
)
def test_classify(exc, kind):
    assert pipeline.classify(exc, "sam3").kind is kind


def test_classify_hub_network_error():
    import httpx2

    error = pipeline.classify(httpx2.ConnectError("refused"), "sam3")
    assert error.kind is ErrorKind.DOWNLOAD_FAILED


@pytest.mark.parametrize("status", [401, 403])
def test_classify_gated(status):
    class Response:
        status_code = status

    inner = Exception("denied")
    inner.response = Response()  # type: ignore[attr-defined]
    outer = OSError("could not load")
    outer.__cause__ = inner
    error = pipeline.classify(outer, "sam3")
    assert error.kind is ErrorKind.MODEL_GATED
    assert "https://huggingface.co/facebook/sam3" in error.message
    assert "HF_TOKEN" in error.message


@needs_ffmpeg
def test_cancel_deletes_frames_in_a_percent_folder(clip, tmp_path):
    out = tmp_path / "100% done"
    params = job_params(clip, out, ("png",))
    slow_decode(params)
    cancel = pipeline.CancelToken()

    def notify(method, event):
        if method == "progress" and event["stage"] == "infer" and event["done"] >= 8:
            cancel.cancel()

    with pytest.raises(WorkerError):
        pipeline.run_job(parse_job(params), cancel, notify)
    assert not out.exists()
    assert not (tmp_path / "100%% done").exists()


@needs_ffmpeg
def test_cancel_during_inference_deletes_outputs_at_once(clip, tmp_path, monkeypatch):
    """The app may kill the worker while a batch is still in the model."""
    out = tmp_path / "out"
    params = job_params(clip, out)
    busy, release = threading.Event(), threading.Event()

    class SlowEngine(FakeEngine):
        calls = 0

        def alpha(self, frames):
            self.calls += 1
            if self.calls == 5:
                busy.set()
                assert release.wait(30)
            return super().alpha(frames)

    monkeypatch.setitem(engines.LOADERS, "fake", lambda repo, options: SlowEngine())
    cancel = pipeline.CancelToken()
    failures: list[WorkerError] = []

    def job():
        try:
            pipeline.run_job(parse_job(params), cancel, lambda method, event: None)
        except WorkerError as error:
            failures.append(error)

    thread = threading.Thread(target=job)
    thread.start()
    try:
        assert busy.wait(30)
        deadline = time.monotonic() + 10
        while not (list(out.glob("*.mov")) and list(out.rglob("*.png"))):
            assert time.monotonic() < deadline, "the encoders never opened their outputs"
            time.sleep(0.05)
        cancel.cancel()
        assert not out.exists(), sorted(out.rglob("*"))
    finally:
        release.set()
        thread.join(30)
    assert [error.kind for error in failures] == [ErrorKind.CANCELLED]
    assert not out.exists()


@needs_ffmpeg
def test_late_cancel_keeps_finished_outputs(clip, tmp_path):
    cancel = pipeline.CancelToken()
    result = run(job_params(clip, tmp_path / "out", ("matte",)), cancel=cancel)
    cancel.cancel()
    assert Path(result["outputs"][0]).is_file()

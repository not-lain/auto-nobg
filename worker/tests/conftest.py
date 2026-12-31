from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

WIDTH, HEIGHT, RATE, FRAMES = 320, 240, 24, 24

needs_ffmpeg = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg not on PATH"
)


@pytest.fixture(autouse=True)
def allow_fake(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUTONOBG_ALLOW_FAKE", "1")
    monkeypatch.delenv("AUTONOBG_MODELS_JSON", raising=False)


@pytest.fixture
def clip(tmp_path: Path) -> Path:
    path = tmp_path / "clip.mp4"
    source = f"testsrc2=size={WIDTH}x{HEIGHT}:rate={RATE}:duration=1"
    argv = ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", source, "-pix_fmt", "yuv420p"]
    subprocess.run([*argv, str(path)], check=True)
    return path


def _output(kind: str, stem: str, out: Path) -> dict:
    """An output the way the app sends it: the encoder writes to `staging`."""
    pix_fmt = "gray" if kind == "matte" else "rgba"
    raw = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo"]
    raw += ["-pix_fmt", pix_fmt, "-s", f"{WIDTH}x{HEIGHT}", "-r", str(RATE), "-i", "pipe:0"]
    if kind == "png":
        name = f"{stem}_nobg_%06d.png".replace(f"{stem}_", f"{stem.replace('%', '%%')}_")
        folder = f"{stem}_nobg_png"
        path = f"{str(out).replace('%', '%%')}/{folder.replace('%', '%%')}/{name}"
        staging = f"{str(out).replace('%', '%%')}/.{folder.replace('%', '%%')}.partial/{name}"
        codec = ["-c:v", "png", "-start_number", "0"]
    else:
        suffix = "matte" if kind == "matte" else "nobg"
        path = str(out / f"{stem}_{suffix}.mov")
        staging = str(out / f".{stem}_{suffix}.partial.mov")
        codec = ["-c:v", "prores_ks", "-profile:v", "4444" if kind == "mov" else "hq"]
        codec += ["-pix_fmt", "yuva444p10le" if kind == "mov" else "yuv422p10le"]
        codec += ["-vendor", "apl0"]
    return {
        "kind": {"mov": "prores4444", "png": "png_seq", "matte": "matte"}[kind],
        "pix_fmt": pix_fmt,
        "path": path,
        "staging": staging,
        "encode_argv": [*raw, *codec, staging],
    }


def unstaged(params: dict) -> dict:
    """The job an app without staged outputs sends: the encoder writes `path`."""
    for output in params["outputs"]:
        output["encode_argv"][-1] = output["path"]
        del output["staging"]
    return params


def job_params(clip: Path, out: Path, formats=("mov", "png", "matte"), **overrides):
    decode = ["ffmpeg", "-loglevel", "error", "-i", str(clip)]
    decode += ["-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
    return {
        "job_id": "j1",
        "model_id": "fake",
        "batch_size": 4,
        "width": WIDTH,
        "height": HEIGHT,
        "frames": FRAMES,
        "decode_argv": decode,
        "outputs": [_output(kind, clip.stem, out) for kind in formats],
        **overrides,
    }


def slow_decode(params) -> None:
    """Loop the input forever at real time, so a job stays running until cancelled."""
    decode = params["decode_argv"]
    at = decode.index("-i")
    decode[at:at] = ["-re", "-stream_loop", "-1"]
    params["frames"] = None


def ffprobe(path: Path | str) -> dict:
    argv = ["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-of", "json"]
    out = subprocess.run([*argv, str(path)], capture_output=True, check=True, encoding="utf-8")
    return json.loads(out.stdout)["streams"][0]


class Worker:
    def __init__(self, argv=(sys.executable, "-m", "auto_nobg_worker"), env=None, **popen):
        self.proc = subprocess.Popen(
            list(argv),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env={**os.environ, **(env or {})},
            **popen,
        )
        self.lines: queue.Queue[bytes] = queue.Queue()
        self.notifications: list[dict] = []
        self.next_id = 0
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        assert self.proc.stdout
        for line in self.proc.stdout:
            self.lines.put(line)

    def write(self, data: bytes):
        assert self.proc.stdin
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def send(self, method, params=None) -> int:
        self.next_id += 1
        message = {"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}}
        self.write(json.dumps(message).encode() + b"\n")
        return self.next_id

    def message(self) -> dict:
        # Every stdout line must be a protocol message.
        message = json.loads(self.lines.get(timeout=60))
        assert message["jsonrpc"] == "2.0"
        return message

    def response(self, request_id) -> dict:
        while True:
            message = self.message()
            if "id" in message:
                assert message["id"] == request_id, message
                return message
            self.notifications.append(message)

    def call(self, method, params=None) -> dict:
        return self.response(self.send(method, params))

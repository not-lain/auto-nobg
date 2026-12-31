"""Shared plumbing for the e2e tests and the verify skill's scripts.

Everything here drives real artifacts: the built binary, the real worker, real ffmpeg.
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

E2E = Path(__file__).resolve().parent
REPO = E2E.parents[1]
# Holds the worker venvs, so it survives between runs. Never the user's real data dir.
CACHE = Path(os.environ.get("AUTONOBG_E2E_CACHE") or E2E / ".cache")
EXE = ".exe" if os.name == "nt" else ""
# A first run installs torch into a fresh venv.
WORKER_TIMEOUT = 1200


def find_binary() -> tuple[Path | None, str]:
    """(path, reason when missing). An AUTONOBG_BIN that points nowhere is an error."""
    env = os.environ.get("AUTONOBG_BIN")
    if env:
        path = Path(env).resolve()
        if not path.is_file():
            raise FileNotFoundError(f"AUTONOBG_BIN={env} does not exist")
        return path, ""
    path = REPO / "dist" / f"autonobg{EXE}"
    if path.is_file():
        return path, ""
    return None, f"no autonobg binary: set AUTONOBG_BIN or build {path}"


@lru_cache
def _uv_dir(*args: str) -> str:
    return subprocess.run(
        ["uv", *args], capture_output=True, text=True, check=True, timeout=60
    ).stdout.strip()


def app_env(data_root: Path | None = None, **extra: str) -> dict[str, str]:
    """Environment for the app with its data dir, mailbox and Resolve dirs redirected.

    Caches that normally live under the redirected variables are pinned to the real ones.
    """
    root = data_root or CACHE / "data"
    home = root / "home"
    home.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.pop("VIRTUAL_ENV", None)
    env.pop("UV_PROJECT_ENVIRONMENT", None)
    env["HF_HOME"] = env.get("HF_HOME") or str(Path.home() / ".cache" / "huggingface")
    if shutil.which("uv"):
        env["UV_CACHE_DIR"] = _uv_dir("cache", "dir")
        env["UV_PYTHON_INSTALL_DIR"] = _uv_dir("python", "dir")
    if os.name == "nt":
        env["LOCALAPPDATA"] = str(home / "LocalAppData")
        env["APPDATA"] = str(home / "AppData")
    else:
        env["HOME"] = str(home)
        env["XDG_DATA_HOME"] = str(home / ".local" / "share")
    env["AUTONOBG_RESOURCE_DIR"] = str(REPO)
    env["AUTONOBG_ALLOW_FAKE"] = "1"
    env["AUTONOBG_ACCEL"] = "cpu"
    env.update(extra)
    return env


def data_dir_of(env: dict[str, str]) -> Path:
    """The app's data dir under `env`, by the rule of docs/bridge.md."""
    if os.name == "nt":
        base = Path(env["LOCALAPPDATA"])
    elif sys.platform == "darwin":
        base = Path(env["HOME"]) / "Library" / "Application Support"
    else:
        base = Path(env["XDG_DATA_HOME"])
    return base / "com.autonobg"


@dataclass
class Result:
    argv: list[str]
    code: int
    stdout: str
    stderr: str

    def __str__(self) -> str:
        return (
            f"$ {subprocess.list2cmdline(self.argv)}\nexit {self.code}\n"
            f"--- stdout\n{self.stdout[-4000:]}\n--- stderr\n{self.stderr[-4000:]}"
        )

    def json(self) -> dict:
        """stdout must be exactly one JSON document."""
        try:
            return json.loads(self.stdout)
        except json.JSONDecodeError as exc:
            raise AssertionError(f"stdout is not a single JSON document ({exc})\n{self}") from None


def popen(argv: list, **kwargs) -> subprocess.Popen:
    """Popen in its own process group, so `kill_tree` also reaches uv and python."""
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen([str(a) for a in argv], **kwargs)


def kill_tree(proc: subprocess.Popen) -> None:
    """Kill a process we started, and its children."""
    if proc.poll() is None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        else:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
    proc.wait(timeout=30)


def run(argv: list, env: dict | None = None, cwd: Path | None = None, timeout: float = 120) -> Result:
    proc = popen(
        argv, env=env, cwd=cwd, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )  # fmt: skip
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(proc)
        out, err = proc.communicate(timeout=30)
        err += f"\n[harness] killed after {timeout}s".encode()
    text = [b.decode("utf-8", "replace") for b in (out, err)]
    return Result([str(a) for a in argv], proc.returncode, *text)


# --- media -------------------------------------------------------------------


def ffmpeg(*args: object) -> None:
    result = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], timeout=180)
    assert result.code == 0, str(result)


def make_video(path: Path, size: str = "320x240", rate: str = "24", audio: bool = False) -> Path:
    """One second of testsrc2, with a 440 Hz tone when `audio`."""
    args: list = ["-f", "lavfi", "-i", f"testsrc2=duration=1:size={size}:rate={rate}"]
    if audio:
        args += ["-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:a", "aac"]
    ffmpeg(*args, "-c:v", "libx264", "-pix_fmt", "yuv420p", path)
    return path


def make_image(path: Path, size: str = "320x240") -> Path:
    ffmpeg("-f", "lavfi", "-i", f"testsrc2=size={size}", "-frames:v", "1", "-pix_fmt", "rgb24", path)
    return path


def probe(path: Path | str) -> dict:
    """The first video stream, with `frames` counted by decoding."""
    result = run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
         "-show_streams", "-of", "json", path]
    )  # fmt: skip
    assert result.code == 0, str(result)
    stream = json.loads(result.stdout)["streams"][0]
    stream["frames"] = int(stream["nb_read_frames"])
    return stream


def audio_codecs(path: Path) -> list[str]:
    result = run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_name",
         "-of", "csv=p=0", path]
    )  # fmt: skip
    assert result.code == 0, str(result)
    return result.stdout.split()


def decode(path: Path | str, pix_fmt: str, filters: str | None = None) -> np.ndarray:
    """Frames as [n, h, w] for gray, else [n, h, w, channels]. `path` may be a %06d pattern."""
    info = probe(path)
    argv = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path)]
    if filters:
        argv += ["-vf", filters]
    argv += ["-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", pix_fmt, "pipe:1"]
    raw = subprocess.run(argv, capture_output=True, check=True, timeout=180).stdout
    channels = {"gray": 1, "rgb24": 3, "rgba": 4}[pix_fmt]
    shape = (-1, info["height"], info["width"], channels)
    frames = np.frombuffer(raw, np.uint8).reshape(shape)
    return frames[..., 0] if channels == 1 else frames


def fake_matte(source: Path) -> np.ndarray:
    """What the `fake` model must produce for `source` (docs/protocol.md): luma > 128."""
    rgb = decode(source, "rgb24")
    luma = rgb @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    matte = np.where(luma > 128, 255, 0).astype(np.uint8)
    assert 0.05 < (matte == 255).mean() < 0.95, "fixture does not exercise both sides of the rule"
    return matte


def mean_error(a: np.ndarray, b: np.ndarray) -> float:
    assert a.shape == b.shape, f"shape {a.shape} != {b.shape}"
    return float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean())


# --- output checks -----------------------------------------------------------


def check_mov(path: Path, expected: np.ndarray) -> None:
    info = probe(path)
    assert info["codec_name"] == "prores" and info["profile"] == "4444", info
    # Encoded as yuva444p10le. FFmpeg 8 decoders report ProRes 4444 as 12 bit.
    assert info["pix_fmt"] in ("yuva444p10le", "yuva444p12le"), info["pix_fmt"]
    assert info["frames"] == len(expected), f"{path}: {info['frames']} frames, want {len(expected)}"
    error = mean_error(decode(path, "gray", "alphaextract"), expected)
    assert error < 2.0, f"{path}: alpha differs from the fake matte, mean error {error:.2f}"


def check_png(frames: list[Path], expected: np.ndarray) -> None:
    from PIL import Image

    assert len(frames) == len(expected), f"{len(frames)} PNG files, want {len(expected)}"
    for i, path in enumerate(frames):
        with Image.open(path) as image:
            assert image.mode == "RGBA", f"{path}: mode {image.mode}, no alpha"
            alpha = np.array(image)[..., 3]
        wrong = float((alpha != expected[i]).mean())
        assert wrong < 0.001, f"{path}: {wrong:.2%} of alpha pixels break the fake rule"


def check_matte(path: Path, expected: np.ndarray) -> None:
    info = probe(path)
    assert info["frames"] == len(expected), f"{path}: {info['frames']} frames, want {len(expected)}"
    assert "yuva" not in info["pix_fmt"], info["pix_fmt"]
    rgb = decode(path, "rgb24")
    assert mean_error(rgb[..., 0], rgb[..., 1]) < 2 and mean_error(rgb[..., 1], rgb[..., 2]) < 2, (
        f"{path}: the matte is not gray"
    )
    error = mean_error(decode(path, "gray"), expected)
    assert error < 3.0, f"{path}: matte differs from the fake matte, mean error {error:.2f}"


# --- MCP ---------------------------------------------------------------------


class McpClient:
    """Newline-delimited JSON-RPC over the stdio of `autonobg mcp`."""

    def __init__(self, argv: list, env: dict, cwd: Path) -> None:
        self.stderr_path = cwd / "mcp-stderr.log"
        self._stderr = self.stderr_path.open("wb")
        self.proc = popen(
            argv, env=env, cwd=cwd, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=self._stderr,
        )  # fmt: skip
        self._lines: queue.Queue[bytes | None] = queue.Queue()
        self._id = 0
        self.notifications: list[dict] = []
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.proc.stdout:
            self._lines.put(line)
        self._lines.put(None)

    def _fail(self, why: str) -> AssertionError:
        tail = self.stderr_path.read_bytes()[-3000:].decode("utf-8", "replace")
        return AssertionError(f"MCP {why} (exit {self.proc.poll()})\n--- stderr\n{tail}")

    def send(self, message: dict) -> None:
        try:
            self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
            self.proc.stdin.flush()
        except OSError as exc:
            raise self._fail(f"stdin closed: {exc}") from None

    def request(self, method: str, params: dict, timeout: float = 120) -> dict:
        self._id += 1
        self.send({"id": self._id, "method": method, "params": params})
        while True:
            try:
                line = self._lines.get(timeout=timeout)
            except queue.Empty:
                raise self._fail(f"{method}: no reply in {timeout}s") from None
            if line is None:
                raise self._fail(f"{method}: server exited before replying")
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                raise self._fail(f"{method}: non-JSON line on stdout: {line[:200]!r}") from None
            if message.get("id") == self._id and "method" not in message:
                if "error" in message:
                    raise self._fail(f"{method}: {message['error']}")
                return message["result"]
            self.notifications.append(message)

    def initialize(self) -> dict:
        result = self.request(
            "initialize",
            {"protocolVersion": "2025-06-18", "capabilities": {},
             "clientInfo": {"name": "e2e", "version": "0"}},
        )  # fmt: skip
        self.send({"method": "notifications/initialized"})
        return result

    def close(self) -> int | None:
        """Close stdin and return the exit code, or None if the server had to be killed."""
        try:
            self.proc.stdin.close()
            return self.proc.wait(timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            return None
        finally:
            kill_tree(self.proc)
            self._stderr.close()


# --- Resolve -----------------------------------------------------------------


class MockResolve:
    """The installed AutoNobg.lua running under luajit against a mock Resolve."""

    def __init__(self, script: Path, work: Path, clip: Path, source_start: int,
                 source_end: int, record_length: int) -> None:  # fmt: skip
        work.mkdir(parents=True, exist_ok=True)
        self.report_path = work / "report.lua.txt"
        self.stop_path = work / "stop"
        self.log_path = work / "mock-resolve.log"
        self._log = self.log_path.open("wb")
        self.proc = popen(
            ["luajit", E2E / "mock_resolve.lua", script, work, clip,
             source_start, source_end, record_length],
            stdout=self._log, stderr=subprocess.STDOUT,
        )  # fmt: skip

    def report(self) -> dict[str, list[dict[str, str]]]:
        """What the script did: {"import": [...], "append": [...], "render": [...]}."""
        out: dict[str, list[dict[str, str]]] = {"import": [], "append": [], "render": []}
        if self.report_path.exists():
            for line in self.report_path.read_text(encoding="utf-8").splitlines():
                kind, *fields = line.split("\t")
                out[kind].append(dict(f.split("=", 1) for f in fields))
        return out

    def log(self) -> str:
        return self.log_path.read_text(encoding="utf-8", errors="replace")[-3000:]

    def close(self) -> None:
        self.stop_path.touch()
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            pass
        kill_tree(self.proc)
        self._log.close()


def install_resolve_script(binary: Path, env: dict, sandbox: Path) -> Path:
    """Run the real installer against the redirected dirs and return the installed script.

    Without --no-watcher it also registers a login item in the registry or launchd, which
    redirecting the environment does not contain.
    """
    result = run([binary, "install-resolve-script", "--no-watcher"], env=env, cwd=sandbox)
    assert result.code == 0, str(result)
    assert result.json()["watcher"] == "skipped", str(result)
    script = Path(result.json()["path"]).resolve()
    assert script.is_file(), f"installer reported {script}, which does not exist"
    assert Path(env["APPDATA" if os.name == "nt" else "HOME"]).resolve() in script.parents, (
        f"installer escaped the sandbox: {script}"
    )
    return script

"""Real weights. `pytest -m slow`. Downloads 885 MB only when AUTONOBG_E2E_DOWNLOAD=1."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import numpy as np
import pytest

import harness

pytestmark = pytest.mark.slow


def subject_clip(folder: Path) -> Path:
    """One second of a shaded red ball on a plain grey backdrop."""
    from PIL import Image

    y, x = np.mgrid[0:480, 0:640]
    distance = np.hypot(x - 320, y - 240)
    shade = 1 - 0.6 * np.clip(np.hypot(x - 280, y - 200) / 200, 0, 1)
    pixels = np.empty((480, 640, 3), np.uint8)
    pixels[:] = (150, 155, 160)
    ball = distance < 140
    pixels[ball] = (shade[ball, None] * np.array([230, 60, 40])).astype(np.uint8)
    Image.fromarray(pixels).save(folder / "ball.png")
    path = folder / "ball.mp4"
    harness.ffmpeg("-loop", "1", "-i", folder / "ball.png", "-t", "1", "-r", "24",
                   "-c:v", "libx264", "-pix_fmt", "yuv420p", path)  # fmt: skip
    return path


def test_feynobg_cuts_out_a_subject(binary, media_tools, tmp_path):
    if not shutil.which("uv"):
        pytest.skip("uv is not on PATH")
    accel = "cu130" if shutil.which("nvidia-smi") and os.sys.platform != "darwin" else "cpu"
    # Its own data dir, so switching torch builds does not re-sync the fast tests' venv.
    env = harness.app_env(harness.CACHE / f"data-{accel}", AUTONOBG_ACCEL=accel)
    hub = Path(env["HF_HOME"]) / "hub" / "models--feyninc--FeyNobg"
    if not list(hub.glob("snapshots/*/model.safetensors")) and (
        os.environ.get("AUTONOBG_E2E_DOWNLOAD") != "1"
    ):
        pytest.skip(f"FeyNobg weights not in {hub}; set AUTONOBG_E2E_DOWNLOAD=1 to fetch them")

    doctor = harness.run([binary, "doctor"], env=env, cwd=tmp_path, timeout=harness.WORKER_TIMEOUT)
    assert doctor.code == 0, str(doctor)
    devices = doctor.json()["worker"]["devices"]
    if accel == "cu130":
        assert devices[0] == "cuda", f"NVIDIA GPU present but the worker has {devices}"

    source = subject_clip(tmp_path)
    result = harness.run(
        [binary, "run", source, "-o", tmp_path / "out", "--device", devices[0]],
        env=env, cwd=tmp_path, timeout=harness.WORKER_TIMEOUT,
    )  # fmt: skip
    assert result.code == 0, str(result)
    assert "falling back" not in result.stderr, str(result)
    mov = tmp_path / "out" / "ball_nobg.mov"
    alpha = harness.decode(mov, "gray", "alphaextract")
    assert len(alpha) == 24
    center = alpha[:, 200:280, 280:360].mean()
    corner = alpha[:, :80, :80].mean()
    assert center > 230 and corner < 25, f"center alpha {center:.0f}, corner {corner:.0f}"

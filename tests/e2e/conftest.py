"""Fixtures. A missing prerequisite skips with its reason; nothing passes without running."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import harness


def need(*tools: str) -> None:
    for tool in tools:
        if not shutil.which(tool):
            pytest.skip(f"{tool} is not on PATH")


@pytest.fixture(scope="session")
def binary() -> Path:
    path, reason = harness.find_binary()
    if path is None:
        pytest.skip(reason)
    return path


@pytest.fixture
def media_tools() -> None:
    need("ffmpeg", "ffprobe")


@pytest.fixture
def app_env(media_tools) -> dict[str, str]:
    """For tests that start the worker."""
    need("uv")
    return harness.app_env()


@pytest.fixture(scope="session")
def media_dir(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("media")


@pytest.fixture(scope="session")
def clip(media_dir) -> Path:
    """24 frames of testsrc2, 320x240."""
    need("ffmpeg", "ffprobe")
    return harness.make_video(media_dir / "clip.mp4")


@pytest.fixture(scope="session")
def audio_clip(media_dir) -> Path:
    """30 frames at 30000/1001 with an audio tone."""
    need("ffmpeg", "ffprobe")
    path = harness.make_video(media_dir / "tone.mp4", rate="30000/1001", audio=True)
    assert harness.probe(path)["frames"] == 30, "fixture"
    return path


@pytest.fixture(scope="session")
def image(media_dir) -> Path:
    need("ffmpeg", "ffprobe")
    return harness.make_image(media_dir / "still.png")


@pytest.fixture
def autonobg(binary, app_env, tmp_path):
    """Run the binary from an empty directory."""

    def call(*args: object, env: dict | None = None, timeout: float = harness.WORKER_TIMEOUT):
        return harness.run([binary, *args], env=env or app_env, cwd=tmp_path, timeout=timeout)

    return call

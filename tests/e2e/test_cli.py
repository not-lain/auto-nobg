"""The `autonobg` command line, as a user or script runs it."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import harness


def run_one(autonobg, source: Path, out: Path, formats: str) -> dict:
    result = autonobg("run", source, "-o", out, "--model", "fake", "--format", formats)
    assert result.code == 0, str(result)
    summary = result.json()
    assert len(summary["results"]) == 1, str(result)
    assert result.stderr.strip(), "no progress on stderr"
    job = summary["results"][0]
    for path in job["outputs"]:
        assert "%" in path or Path(path).is_file(), f"reported output is missing: {path}"
    return job


def check_outputs(out: Path, stem: str, formats: str, source: Path) -> None:
    expected = harness.fake_matte(source)
    names = formats.split(",")
    if "mov" in names:
        harness.check_mov(out / f"{stem}_nobg.mov", expected)
    if "png" in names:
        frames = sorted((out / f"{stem}_nobg_png").glob("*.png"))
        want = [f"{stem}_nobg_{i:06d}.png" for i in range(len(expected))]
        assert [p.name for p in frames] == want
        harness.check_png(frames, expected)
    if "matte" in names:
        harness.check_matte(out / f"{stem}_matte.mov", expected)
    made = {p.name for p in out.iterdir()}
    wanted = {"mov": f"{stem}_nobg.mov", "png": f"{stem}_nobg_png", "matte": f"{stem}_matte.mov"}
    assert made == {wanted[n] for n in names}, "unexpected files in the output folder"


@pytest.mark.parametrize("formats", ["mov", "png", "matte", "mov,png,matte"])
def test_run_formats(autonobg, clip, tmp_path, formats):
    out = tmp_path / "out"
    job = run_one(autonobg, clip, out, formats)
    assert job["frames"] == 24
    assert len(job["outputs"]) == len(formats.split(","))
    check_outputs(out, "clip", formats, clip)


def test_run_clip_with_audio_keeps_every_frame_and_rate(autonobg, audio_clip, tmp_path):
    out = tmp_path / "out"
    job = run_one(autonobg, audio_clip, out, "mov,matte")
    assert job["frames"] == 30
    check_outputs(out, "tone", "mov,matte", audio_clip)
    assert harness.probe(out / "tone_nobg.mov")["r_frame_rate"] == "30000/1001"
    # docs/protocol.md: the ProRes 4444 output carries the source audio, the matte none.
    assert harness.audio_codecs(out / "tone_nobg.mov") == ["pcm_s16le"]
    assert harness.audio_codecs(out / "tone_matte.mov") == []


def test_run_two_inputs_with_the_same_stem(autonobg, clip, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    twin = harness.make_video(other / "clip.mp4")
    out = tmp_path / "out"
    result = autonobg("run", clip, twin, "-o", out, "--model", "fake")
    assert result.code == 0, str(result)
    assert sorted(p.name for p in out.iterdir()) == ["clip_2_nobg.mov", "clip_nobg.mov"]


@pytest.mark.parametrize(
    ("folder_name", "stem"),
    [("my clips é", "shot é"), ("100% done", "shot 50%")],
    ids=["spaces-unicode", "percent"],
)
def test_run_awkward_paths(autonobg, clip, tmp_path, folder_name, stem):
    folder = tmp_path / folder_name
    folder.mkdir()
    source = folder / f"{stem}.mp4"
    source.write_bytes(clip.read_bytes())
    out = folder / "out"
    run_one(autonobg, source, out, "mov,png")
    expected = harness.fake_matte(clip)
    harness.check_mov(out / f"{stem}_nobg.mov", expected)
    harness.check_png(sorted((out / f"{stem}_nobg_png").iterdir()), expected)


def test_image_in_png_out(autonobg, image, tmp_path):
    out = tmp_path / "out"
    job = run_one(autonobg, image, out, "png")
    assert job["frames"] == 1
    assert [p.name for p in out.iterdir()] == ["still_nobg.png"]
    harness.check_png([out / "still_nobg.png"], harness.fake_matte(image))


def test_missing_input_exits_1(autonobg, tmp_path):
    result = autonobg("run", tmp_path / "nope.mp4", "-o", tmp_path / "out", "--model", "fake")
    assert result.code == 1, str(result)
    assert "nope.mp4" in result.stderr, str(result)
    assert result.json()["results"] == [], str(result)


def test_one_bad_input_does_not_stop_the_rest(autonobg, clip, tmp_path):
    out = tmp_path / "out"
    result = autonobg("run", tmp_path / "nope.mp4", clip, "-o", out, "--model", "fake")
    assert result.code == 1, str(result)
    assert len(result.json()["results"]) == 1, str(result)
    harness.check_mov(out / "clip_nobg.mov", harness.fake_matte(clip))


@pytest.mark.parametrize(
    "args",
    [
        ["frobnicate"],
        ["run", "{clip}", "-o", "out", "--bogus"],
        ["run", "{clip}"],
        ["run", "-o", "out"],
        ["run", "{clip}", "-o", "out", "--format", "gif"],
        ["run", "{clip}", "-o", "out", "--model", "no-such-model"],
        ["run", "{clip}", "-o", "out", "--device", "tpu"],
        ["run", "{clip}", "-o", "out", "--batch", "0"],
    ],
    ids=["command", "flag", "no-out", "no-input", "format", "model", "device", "batch"],
)
def test_bad_usage_exits_2(autonobg, clip, tmp_path, args):
    result = autonobg(*[a.replace("{clip}", str(clip)) for a in args])
    assert result.code == 2, str(result)
    assert result.stdout == "", str(result)
    assert json.loads(result.stderr.strip().splitlines()[-1])["error"], str(result)
    assert not (tmp_path / "out").exists(), "a usage error wrote files"


def test_fake_model_is_refused_without_the_env_var(autonobg, app_env, clip, tmp_path):
    env = {k: v for k, v in app_env.items() if k != "AUTONOBG_ALLOW_FAKE"}
    result = autonobg("run", clip, "-o", tmp_path / "out", "--model", "fake", env=env)
    assert result.code == 2, str(result)
    assert not (tmp_path / "out").exists()


def test_models_list(autonobg, app_env):
    result = autonobg("models", "list")
    assert result.code == 0, str(result)
    listing = result.json()
    assert listing["default"] == "feynobg"
    assert {m["id"] for m in listing["models"]} == {"feynobg", "sam3", "fake"}
    env = {k: v for k, v in app_env.items() if k != "AUTONOBG_ALLOW_FAKE"}
    hidden = autonobg("models", "list", env=env).json()
    assert {m["id"] for m in hidden["models"]} == {"feynobg", "sam3"}


def test_doctor(autonobg, app_env):
    result = autonobg("doctor")
    assert result.code == 0, str(result)
    report = result.json()
    assert report["ffmpeg"] and report["ffprobe"] and report["uv"], report
    assert report["error"] is None, report
    assert "cpu" in report["worker"]["devices"], report
    assert Path(report["data_dir"]) == harness.data_dir_of(app_env), "doctor left the sandbox"


def login_item() -> str | None:
    """The real registry value, read only. None elsewhere and when unset."""
    if os.name != "nt":
        return None
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run"
        ) as key:
            return winreg.QueryValueEx(key, "AutoNobgWatcher")[0]
    except FileNotFoundError:
        return None


# Never run these without --dry-run: they change what starts when the user logs in.
@pytest.mark.parametrize("command", ["install-watcher", "uninstall-watcher"])
def test_watcher_dry_run_prints_the_plan_and_changes_nothing(autonobg, app_env, command):
    before = login_item()
    home = Path(app_env["APPDATA" if os.name == "nt" else "HOME"])
    files = set(home.rglob("*watcher*"))
    result = autonobg(command, "--dry-run")
    assert result.code == 0, str(result)
    assert "watcher" in result.stdout.lower(), str(result)
    if command == "install-watcher":
        assert "--resolve-watcher" in result.stdout, str(result)
    assert login_item() == before, "a dry run changed the login item"
    assert set(home.rglob("*watcher*")) == files, "a dry run wrote files"

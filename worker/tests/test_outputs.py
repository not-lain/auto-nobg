"""Staged outputs: an existing good output survives everything but success."""

import sys
from pathlib import Path

import pytest
from conftest import FRAMES, ffprobe, job_params, needs_ffmpeg, slow_decode, unstaged

from auto_nobg_worker import pipeline
from auto_nobg_worker.protocol import ErrorKind, WorkerError, parse_job

OLD = b"previous run"


def run(params, notify=lambda method, event: None, cancel=None):
    return pipeline.run_job(parse_job(params), cancel or pipeline.CancelToken(), notify)


def previous_outputs(out: Path) -> dict[Path, bytes]:
    """What an earlier run of the `clip` job left, plus a file of the user's own."""
    files = [out / "clip_nobg.mov", out / "clip_matte.mov", out / "clip_nobg_png/notes.txt"]
    # More frames than the job makes, so stale ones would show.
    files += [out / f"clip_nobg_png/clip_nobg_{i:06d}.png" for i in range(FRAMES + 3)]
    (out / "clip_nobg_png").mkdir(parents=True)
    for file in files:
        file.write_bytes(OLD)
    return dict.fromkeys(files, OLD)


def contents(out: Path) -> dict[Path, bytes]:
    return {f: f.read_bytes() for f in out.rglob("*") if f.is_file()}


def partials(out: Path) -> list[Path]:
    return list(out.rglob("*.partial*"))


def cancel_while_encoding(params) -> None:
    slow_decode(params)
    cancel = pipeline.CancelToken()

    def notify(method, event):
        if method == "progress" and event["stage"] == "infer" and event["done"] >= 8:
            cancel.cancel()

    with pytest.raises(WorkerError) as error:
        run(params, notify, cancel)
    assert error.value.kind is ErrorKind.CANCELLED


@needs_ffmpeg
def test_cancel_keeps_the_previous_outputs(clip, tmp_path):
    out = tmp_path / "out"
    before = previous_outputs(out)
    cancel_while_encoding(job_params(clip, out))
    assert contents(out) == before
    assert not partials(out)


# What a Chocolatey or Scoop `ffmpeg.exe` shim does: run the real ffmpeg as a child.
SHIM = "import subprocess, sys; sys.exit(subprocess.call(sys.argv[1:]))"


@needs_ffmpeg
def test_cancel_through_an_ffmpeg_shim_removes_the_partials(clip, tmp_path):
    out = tmp_path / "out"
    before = previous_outputs(out)
    params = job_params(clip, out)
    for output in params["outputs"]:
        output["encode_argv"] = [sys.executable, "-c", SHIM, *output["encode_argv"]]
    cancel_while_encoding(params)
    assert contents(out) == before
    assert not partials(out)


@needs_ffmpeg
def test_failure_keeps_the_previous_outputs(clip, tmp_path):
    out = tmp_path / "out"
    before = previous_outputs(out)
    params = job_params(clip, out)
    params["outputs"][2]["encode_argv"].insert(-1, "-no-such-option")
    with pytest.raises(WorkerError) as error:
        run(params)
    assert error.value.kind is ErrorKind.FFMPEG_FAILED
    assert contents(out) == before
    assert not partials(out)


@needs_ffmpeg
def test_success_replaces_the_previous_outputs(clip, tmp_path):
    out = tmp_path / "out"
    previous_outputs(out)
    result = run(job_params(clip, out))
    assert result["outputs"][0] == str(out / "clip_nobg.mov")
    for name in ("clip_nobg.mov", "clip_matte.mov"):
        assert int(ffprobe(out / name)["nb_read_frames"]) == FRAMES
    folder = out / "clip_nobg_png"
    frames = [f"clip_nobg_{i:06d}.png" for i in range(FRAMES)]
    assert sorted(f.name for f in folder.iterdir()) == [*frames, "notes.txt"]
    assert (folder / "notes.txt").read_bytes() == OLD
    assert (folder / frames[0]).read_bytes() != OLD
    assert not partials(out)


@needs_ffmpeg
def test_leftovers_of_a_killed_run_stay_out_of_the_result(clip, tmp_path):
    out = tmp_path / "100% done"
    stale = out / ".clip_nobg_png.partial" / "clip_nobg_000099.png"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(OLD)
    run(job_params(clip, out, ("png",)))
    assert len(list((out / "clip_nobg_png").iterdir())) == FRAMES
    assert not partials(out)


@needs_ffmpeg
def test_locked_destination_is_retried(clip, tmp_path, monkeypatch):
    import os

    out = tmp_path / "out"
    previous_outputs(out)
    replace, rename = os.replace, os.rename
    refused: dict[object, int] = {}

    def flaky(real):
        def call(source, target):
            refused[source] = refused.get(source, 0) + 1
            if refused[source] <= 3:
                raise PermissionError("in use")
            real(source, target)

        return call

    monkeypatch.setattr(os, "replace", flaky(replace))
    monkeypatch.setattr(os, "rename", flaky(rename))
    run(job_params(clip, out))
    assert int(ffprobe(out / "clip_nobg.mov")["nb_read_frames"]) == FRAMES
    assert len(list((out / "clip_nobg_png").glob("*.png"))) == FRAMES
    assert not partials(out)


@needs_ffmpeg
def test_destination_that_stays_locked_keeps_the_previous_outputs(clip, tmp_path, monkeypatch):
    import os

    out = tmp_path / "out"
    before = previous_outputs(out)
    rename = os.rename

    def locked(source, target):
        if Path(source).name == ".clip_nobg_png.partial":
            raise PermissionError("in use")
        rename(source, target)

    monkeypatch.setattr(os, "rename", locked)
    with pytest.raises(WorkerError, match="cannot move the finished output"):
        run(job_params(clip, out, ("png",)))
    assert contents(out) == before
    assert not partials(out)


@needs_ffmpeg
def test_without_staging_success_writes_path(clip, tmp_path):
    out = tmp_path / "100% done"
    result = run(unstaged(job_params(clip, out)))
    assert int(ffprobe(result["outputs"][0])["nb_read_frames"]) == FRAMES
    assert len(list((out / "clip_nobg_png").glob("*.png"))) == FRAMES
    assert [f.name for f in tmp_path.iterdir() if f.is_dir()] == ["100% done"]


@needs_ffmpeg
def test_without_staging_cancel_deletes_only_new_files(clip, tmp_path):
    out = tmp_path / "out"
    cancel_while_encoding(unstaged(job_params(clip, out)))
    assert not out.exists()

    # The encoder writes `path` directly here, so an old output can be overwritten,
    # but the worker does not delete it.
    before = previous_outputs(out)
    cancel_while_encoding(unstaged(job_params(clip, out)))
    assert set(contents(out)) == set(before)


@pytest.mark.parametrize(
    "change",
    [
        {"staging": "elsewhere.mov"},
        {"staging": "m.png", "encode_argv": ["ffmpeg", "m.png"]},
        {"staging": ""},
    ],
)
def test_bad_staging_is_refused(change):
    output = {"kind": "matte", "pix_fmt": "gray", "path": "m.mov", "encode_argv": ["f", "m.mov"]}
    job = {"job_id": "j", "model_id": "fake", "width": 2, "height": 2, "decode_argv": ["f"]}
    with pytest.raises(WorkerError) as error:
        parse_job({**job, "outputs": [{**output, **change}]})
    assert error.value.kind is ErrorKind.BAD_REQUEST

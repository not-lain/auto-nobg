"""Resolve mode end to end: the real installer, the real Lua, `autonobg resolve`."""

from __future__ import annotations

from pathlib import Path

import pytest

import harness
from conftest import need

RECORD_START = 86400


@pytest.fixture
def resolve_session(binary, app_env, tmp_path):
    need("luajit")
    started: list[harness.MockResolve] = []

    def start(clip: Path, source_start: int, source_end: int, record_length: int):
        script = harness.install_resolve_script(binary, app_env, tmp_path)
        mailbox = harness.data_dir_of(app_env) / "resolve-bridge"
        for stale in ("request.lua", "request.lua.tmp", "ack.txt", "response.txt"):
            (mailbox / stale).unlink(missing_ok=True)
        mock = harness.MockResolve(
            script, tmp_path / "mock", clip, source_start, source_end, record_length
        )
        started.append(mock)
        return mock

    yield start
    for mock in started:
        mock.close()


def process_selection(autonobg, mock, out: Path, formats: str) -> dict:
    result = autonobg("resolve", "--model", "fake", "--format", formats, "-o", out)
    context = f"{result}\n--- mock Resolve\n{mock.log()}"
    assert result.code == 0, context
    summary = result.json()
    assert summary["failed"] == [], context
    assert [p["ok"] for p in summary["placed"]] == [True] * len(formats.split(",")), context
    return summary


def test_resolve_places_the_source_range(autonobg, resolve_session, clip, tmp_path):
    # Frames 6..17 of the clip are on the timeline.
    mock = resolve_session(clip, 6, 18, 12)
    out = tmp_path / "out"
    summary = process_selection(autonobg, mock, out, "mov,png,matte")
    expected = harness.fake_matte(clip)[6:18]
    harness.check_mov(out / "shot_nobg.mov", expected)
    harness.check_matte(out / "shot_matte.mov", expected)
    harness.check_png(sorted((out / "shot_nobg_png").glob("*.png")), expected)

    report = mock.report()
    assert [i["ok"] for i in report["import"]] == ["true"] * 3, report
    assert {i["bin"] for i in report["import"]} == {"auto-nobg"}, report
    sequence = next(i for i in report["import"] if i["path"].endswith(".png"))
    assert (sequence["start_index"], sequence["end_index"]) == ("0", "11"), sequence
    assert len(report["append"]) == 3, report
    for append in report["append"]:
        assert (append["start"], append["end"], append["record"]) == ("0", "11", str(RECORD_START))
        assert int(append["track"]) > 1, "placed on the source track"
    tracks = [p["track"] for p in summary["placed"]]
    assert len(set(tracks)) == 3, tracks
    assert report["render"] == []


def test_resolve_renders_a_retimed_clip_first(autonobg, resolve_session, clip, tmp_path):
    # 18 source frames over 12 record frames: retimed, so Resolve has to render it.
    mock = resolve_session(clip, 0, 18, 12)
    out = tmp_path / "out"
    process_selection(autonobg, mock, out, "mov")
    report = mock.report()
    assert [r["frames"] for r in report["render"]] == ["12"], report
    rendered = Path(report["render"][0]["path"])
    harness.check_mov(out / "shot_nobg.mov", harness.fake_matte(rendered))


def test_resolve_without_resolve_fails_fast(autonobg, binary, app_env, tmp_path):
    mailbox = harness.data_dir_of(app_env) / "resolve-bridge"
    (mailbox / "response.txt").unlink(missing_ok=True)
    result = autonobg("resolve", "--model", "fake", "-o", tmp_path / "out", timeout=60)
    assert result.code == 1, str(result)
    assert "AutoNobg" in result.stderr, str(result)
    assert not (mailbox / "request.lua").exists(), "the request outlived the call"

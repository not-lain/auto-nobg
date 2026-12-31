"""Heartbeats through the steps that are otherwise silent, and download progress."""

import sys
import time

import pytest
from conftest import job_params, needs_ffmpeg

from auto_nobg_worker import engines, models, pipeline
from auto_nobg_worker.__main__ import Server
from auto_nobg_worker.engines import FakeEngine
from auto_nobg_worker.protocol import parse_job

BEAT_S = 0.05
SLOW_S = 2.0  # long enough for 4 beats on a slow CI runner


@pytest.fixture(autouse=True)
def fast_heartbeat(monkeypatch):
    monkeypatch.setattr(pipeline, "HEARTBEAT_S", BEAT_S)


def slow_download(spec, on_progress):
    on_progress(0, 100)
    on_progress(40, 100)
    time.sleep(SLOW_S)
    on_progress(100, 100)


def stages(events):
    return [p["stage"] for _, p in events]


@needs_ffmpeg
def test_job_beats_while_downloading_loading_and_finalizing(clip, tmp_path, monkeypatch):
    def slow_load(repo, options):
        time.sleep(SLOW_S)
        return FakeEngine()

    monkeypatch.setitem(engines.LOADERS, "fake", slow_load)
    monkeypatch.setattr(models, "is_cached", lambda spec: False)
    monkeypatch.setattr(models, "download", slow_download)
    params = job_params(clip, tmp_path / "out", ("matte",))
    # An encoder that is slow to finish after its stdin closes.
    late = f"import sys,time; sys.stdin.buffer.read(); time.sleep({SLOW_S}); open(sys.argv[1],'w')"
    staging = params["outputs"][0]["staging"]
    params["outputs"][0]["encode_argv"] = [sys.executable, "-c", late, staging]
    events = []

    pipeline.run_job(parse_job(params), pipeline.CancelToken(), lambda m, p: events.append((m, p)))

    seen = stages(events)
    assert seen[0] == "load_model"
    for stage in ("download", "load_model", "finalize"):
        assert seen.count(stage) >= 4, (stage, seen)
    # A heartbeat repeats the latest bytes.
    assert [p["done"] for _, p in events if p["stage"] == "download"].count(40) >= 4
    count = len(events)
    time.sleep(4 * BEAT_S)
    assert len(events) == count, "a heartbeat outlived its job"


def test_pull_beats_and_reports_bytes(monkeypatch):
    sent = []
    monkeypatch.setattr(models, "download", slow_download)
    server = Server(out=None)  # type: ignore[arg-type]
    monkeypatch.setattr(server, "send", sent.append)

    assert server._pull("fake", "pull:fake") == {"model_id": "fake", "downloaded": True}

    params = [m["params"] for m in sent]
    assert {p["stage"] for p in params} == {"download"}
    assert [p["done"] for p in params].count(40) >= 4
    assert (params[-1]["done"], params[-1]["total"]) == (100, 100)

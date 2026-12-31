import pytest
from conftest import FRAMES, Worker, job_params, needs_ffmpeg, slow_decode


@pytest.fixture
def worker():
    w = Worker()
    yield w
    w.proc.kill()
    w.proc.wait()


def kind(message) -> str:
    return message["error"]["data"]["kind"]


def test_hello_errors_and_shutdown(worker):
    hello = worker.call("hello")["result"]
    assert hello["worker_version"] == "0.1.0"
    assert hello["default_device"] == hello["devices"][0]
    assert hello["devices"][-1] == "cpu"

    missing = worker.call("nope")
    assert (missing["error"]["code"], kind(missing)) == (-32601, "METHOD_NOT_FOUND")
    worker.write(b"not json\n")
    assert kind(worker.response(None)) == "PARSE_ERROR"
    assert kind(worker.call("job.run", {"job_id": "x"})) == "BAD_REQUEST"
    assert kind(worker.call("models.status", {"model_id": "nope"})) == "MODEL_UNKNOWN"
    assert worker.call("models.status", {"model_id": "fake"})["result"]["downloaded"]
    assert worker.call("models.pull", {"model_id": "fake"})["result"]["downloaded"]
    assert worker.call("job.cancel", {"job_id": "x"})["result"]["cancelled"] is False

    assert worker.call("shutdown")["result"] == {}
    assert worker.proc.wait(timeout=30) == 0


@needs_ffmpeg
def test_job_run(worker, clip, tmp_path):
    result = worker.call("job.run", job_params(clip, tmp_path / "out"))["result"]
    assert result["frames"] == FRAMES
    assert {n["method"] for n in worker.notifications} == {"progress"}


@needs_ffmpeg
def test_busy_and_cancel(worker, clip, tmp_path):
    params = job_params(clip, tmp_path / "out")
    slow_decode(params)
    job = worker.send("job.run", params)
    assert worker.message()["params"]["stage"] == "load_model"

    assert kind(worker.call("job.run", params)) == "BUSY"
    assert kind(worker.call("models.pull", {"model_id": "fake"})) == "BUSY"

    cancel = worker.send("job.cancel", {"job_id": "j1"})
    assert worker.response(cancel)["result"] == {"job_id": "j1", "cancelled": True}
    assert kind(worker.response(job)) == "CANCELLED"
    assert not [p for p in (tmp_path / "out").rglob("*") if p.is_file()]


@needs_ffmpeg
@pytest.mark.parametrize("how", ["shutdown", "eof"])
def test_stopping_cancels_the_job(worker, clip, tmp_path, how):
    params = job_params(clip, tmp_path / "out")
    slow_decode(params)
    job = worker.send("job.run", params)
    assert worker.message()["params"]["stage"] == "load_model"
    if how == "shutdown":
        stop = worker.send("shutdown")
        assert kind(worker.response(job)) == "CANCELLED"
        assert worker.response(stop)["result"] == {}
    else:
        worker.proc.stdin.close()
        assert kind(worker.response(job)) == "CANCELLED"
    assert worker.proc.wait(timeout=30) == 0

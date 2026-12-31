"""Real weights on a real GPU. Downloads about 1 GB on first run."""

import subprocess
from pathlib import Path

import numpy as np
import pytest
from conftest import FRAMES, Worker, ffprobe, job_params, needs_ffmpeg
from test_pipeline import rgba_frame

from auto_nobg_worker import models, pipeline
from auto_nobg_worker.protocol import ErrorKind, WorkerError, parse_job

pytestmark = pytest.mark.slow


def require_cuda():
    import torch

    if not torch.cuda.is_available():
        pytest.skip("no CUDA")


def run_real(clip: Path, out: Path, model_id: str, **overrides):
    events: list[tuple[str, dict]] = []
    params = job_params(
        clip, out, ("mov", "png"), model_id=model_id, device="cuda", batch_size=2, **overrides
    )
    result = pipeline.run_job(
        parse_job(params), pipeline.CancelToken(), lambda m, p: events.append((m, p))
    )
    print(model_id, result["frames"], "frames", result["elapsed_s"], "s", result["fps"], "fps")
    assert result["frames"] == FRAMES
    assert not [p for m, p in events if m == "log"], "fell back from CUDA"
    assert ffprobe(result["outputs"][0])["codec_tag_string"] == "ap4h"
    pngs = sorted(Path(result["outputs"][1]).parent.glob("*.png"))
    return rgba_frame(pngs[0])[..., 3]


@needs_ffmpeg
@pytest.mark.parametrize("half", [True, False])
def test_feynobg_cuda(tmp_path, half):
    require_cuda()
    pulled = models.pull("feynobg", lambda done, total: None)
    assert pulled["downloaded"]
    assert models.status("feynobg")["downloaded"]
    # A white disc on black: the matte has to find the disc.
    clip = tmp_path / "disc.mp4"
    make_disc(clip)
    alpha = run_real(clip, tmp_path / "out", "feynobg", half=half, refine_foreground=True)
    assert alpha[120, 160] > 200
    assert alpha[10, 10] < 50
    assert 0.05 < np.mean(alpha > 128) < 0.5


@needs_ffmpeg
@pytest.mark.parametrize(
    "offline", [{"HF_HUB_OFFLINE": "1"}, {"HF_ENDPOINT": "http://127.0.0.1:9"}], ids=str
)
def test_cached_model_runs_without_network(tmp_path, offline):
    if not models.status("feynobg")["downloaded"]:
        pytest.skip("feynobg is not downloaded")
    clip = tmp_path / "disc.mp4"
    make_disc(clip)
    # A subprocess: huggingface_hub reads these variables at import time.
    worker = Worker(env=offline)
    try:
        params = job_params(clip, tmp_path, ("mov",), model_id="feynobg")
        response = worker.call("job.run", params)
    finally:
        worker.proc.kill()
        worker.proc.wait()
    assert "result" in response, response
    assert "download" not in {n["params"].get("stage") for n in worker.notifications}
    assert (tmp_path / "disc_nobg.mov").is_file()


@needs_ffmpeg
def test_sam3_cuda(tmp_path):
    require_cuda()
    if not models.status("sam3")["downloaded"]:
        pytest.skip("facebook/sam3 is gated and not downloaded")
    clip = tmp_path / "disc.mp4"
    make_disc(clip)
    alpha = run_real(clip, tmp_path / "out", "sam3", prompt="the circle")
    assert alpha[120, 160] > 200
    assert alpha[10, 10] < 50


def test_live_search():
    from auto_nobg_worker import hub

    rows = hub.search("birefnet", 20, True, True)["results"]
    for r in rows:
        print(r["compat"], r["repo"], r["reason"] or "")
    # Every candidate is checked by default, and the ones that cannot load are dropped.
    assert {r["compat"] for r in rows} <= {"verified", "compatible", "unknown"}
    # Few downloads, so it is found only because the candidate pool is wide.
    assert "nobg/BiRefNet" in [r["repo"] for r in rows if r["compat"] != "unknown"]
    assert rows[0]["last_modified"] and rows[0]["downloads"] >= 0
    original = hub.inspect("ZhengPeng7/BiRefNet", models.weight_size)
    assert original["compat"] == "incompatible" and "original BiRefNet" in original["reason"]
    found = hub.inspect("feyninc/FeyNobg", models.weight_size)
    assert found["compat"] == "verified" and found["size_bytes"] > 1_000_000_000
    assert found["license"] and found["description"]


@needs_ffmpeg
@pytest.mark.parametrize("repo", ["feyninc/FeyNobg", "nobg/BiRefNet"])
def test_hub_id_loads(tmp_path, repo):
    require_cuda()
    clip = tmp_path / "disc.mp4"
    make_disc(clip)
    alpha = run_real(clip, tmp_path / "out", f"hf:{repo}")
    assert alpha[120, 160] > 200
    assert alpha[10, 10] < 50


@needs_ffmpeg
def test_hub_repo_in_another_layout_is_refused(tmp_path):
    """Loaded non-strictly, this repo keeps random weights and returns noise."""
    require_cuda()
    clip = tmp_path / "disc.mp4"
    make_disc(clip)
    with pytest.raises(WorkerError) as error:
        run_real(clip, tmp_path / "out", "hf:ZhengPeng7/BiRefNet")
    assert error.value.kind is ErrorKind.MODEL_UNKNOWN
    assert "nobg format" in error.value.message
    assert "remote code" in error.value.message


def make_disc(path: Path):
    source = "color=black:size=320x240:rate=24:duration=1,format=gray"
    disc = "geq=lum='if(lt(hypot(X-160,Y-120),60),235,16)'"
    argv = ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", f"{source},{disc}"]
    subprocess.run([*argv, "-pix_fmt", "yuv420p", str(path)], check=True)

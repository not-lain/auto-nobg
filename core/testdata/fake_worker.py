"""Scripted stand-in for the worker, for core/worker_tests.blood. Stdlib only."""

import json
import os
import sys
import time


def send(message):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
    sys.stdout.flush()


def result(request_id, value):
    send({"id": request_id, "result": value})


def error(request_id, code, kind, message):
    send({"id": request_id, "error": {"code": code, "message": message, "data": {"kind": kind, "detail": ""}}})


def progress(job_id, done):
    send({"method": "progress", "params": {"job_id": job_id, "stage": "infer", "done": done, "total": 3, "fps": 1.5}})


def run_job(request_id, params):
    job_id = params["job_id"]
    if job_id == "die" or any(os.path.basename(arg) == "die.mp4" for arg in params.get("decode_argv", [])):
        sys.stderr.write("Traceback: the worker fell over\n")
        sys.exit(3)
    if job_id == "hang":
        progress(job_id, 1)
        time.sleep(600)
    if job_id == "stall-until-cancelled":
        cancel = json.loads(sys.stdin.readline())
        assert cancel["method"] == "job.cancel"
        sys.stderr.write("cleaned up after job.cancel\n")
        sys.stderr.flush()
        result(cancel["id"], {"job_id": job_id, "cancelled": True})
        error(request_id, 1012, "CANCELLED", "cancelled")
        return
    if job_id == "busy-stderr":
        # Three times the one second limit with nothing on stdout.
        for _ in range(10):
            time.sleep(0.3)
            sys.stderr.write("installing\n")
            sys.stderr.flush()
        result(request_id, {"job_id": job_id, "outputs": []})
        return
    if job_id == "slow":
        for done in (1, 2, 3):
            time.sleep(1.2)
            progress(job_id, done)
        result(request_id, {"job_id": job_id, "outputs": []})
        return
    if job_id == "cancel-me":
        progress(job_id, 1)
        cancel = json.loads(sys.stdin.readline())
        assert cancel["method"] == "job.cancel"
        result(cancel["id"], {"job_id": cancel["params"]["job_id"], "cancelled": True})
        error(request_id, 1012, "CANCELLED", "cancelled")
        return
    # More than a pipe buffer: the client has to drain stderr while it waits.
    sys.stderr.write("warning: noise\n" * 20000)
    sys.stderr.flush()
    print("not a protocol line", flush=True)
    send({"method": "log", "params": {"level": "warn", "message": "using the CPU"}})
    for done in (1, 2, 3):
        progress(job_id, done)
    result(request_id, {"job_id": job_id, "frames": 3, "elapsed_s": 0.1, "fps": 30.0, "outputs": ["a.mov"]})


def hub_result(repo, compat, downloads, prompts=False, gated=False):
    loader = {"unknown": None}.get(compat, "sam3" if prompts else "auto")
    return {
        "repo": repo, "model_id": "hf:" + repo, "downloads": downloads, "likes": 7,
        "tags": ["image-segmentation"], "pipeline_tag": "image-segmentation", "gated": gated,
        "loader": loader, "compat": compat, "prompts": prompts, "last_modified": "2026-10-01T12:00:00Z",
    }


def search(request_id, params):
    if params["query"] == "offline":
        error(request_id, 1003, "DOWNLOAD_FAILED", "no network")
        return
    if params["query"] == "garbled":
        result(request_id, {"nope": True})
        return
    results = [
        hub_result("acme/matte-hr", "verified", 900),
        hub_result("acme/sam3-ft", "likely", 50, prompts=True, gated=True),
    ]
    if not params["only_compatible"]:
        results.append(hub_result("acme/other", "unknown", 5000))
    result(request_id, {"query": params["query"], "results": results[: params["limit"]]})


def inspect(request_id, params):
    repo = params["repo"]
    if repo == "acme/missing":
        error(request_id, 1003, "DOWNLOAD_FAILED", "404 for " + repo)
        return
    compat = "unknown" if repo == "acme/other" else "likely"
    extra = {"size_bytes": 885000000, "license": "mit", "description": None}
    result(request_id, {**hub_result(repo, compat, 900), **extra})


def main():
    for line in iter(sys.stdin.readline, ""):
        request = json.loads(line)
        method, request_id = request["method"], request["id"]
        if method == "hello":
            result(request_id, {
                "worker_version": "0.0.0-fake", "nobg_version": "0", "torch_version": "0",
                "python_version": "3", "devices": ["cpu"], "default_device": "cpu", "gpu_name": None,
                "marker": os.environ.get("AUTONOBG_TEST_MARKER", ""),
            })
        elif method == "job.run":
            run_job(request_id, request["params"])
        elif method == "models.search":
            search(request_id, request["params"])
        elif method == "models.inspect":
            inspect(request_id, request["params"])
        elif method == "shutdown":
            result(request_id, {})
            return
        else:
            error(request_id, -32601, "METHOD_NOT_FOUND", "unknown method")


if __name__ == "__main__":
    main()

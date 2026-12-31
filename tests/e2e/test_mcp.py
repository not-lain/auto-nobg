"""`autonobg mcp`: the server an agent talks to."""

from __future__ import annotations

from pathlib import Path

import pytest

import harness


@pytest.fixture
def server(binary, app_env, tmp_path):
    client = harness.McpClient([binary, "mcp"], app_env, tmp_path)
    try:
        client.initialize()
        yield client
    finally:
        client.close()


def call(server, name: str, arguments: dict) -> dict:
    return server.request(
        "tools/call", {"name": name, "arguments": arguments}, timeout=harness.WORKER_TIMEOUT
    )


def test_tools_list(server):
    tools = {t["name"]: t for t in server.request("tools/list", {})["tools"]}
    assert {"remove_background", "probe_media", "list_models", "doctor"} <= set(tools)
    schema = tools["remove_background"]["inputSchema"]
    assert {"inputs", "out_dir"} <= set(schema["required"]), schema


def test_remove_background(server, clip, image, tmp_path):
    out = tmp_path / "out"
    result = call(server, "remove_background", {
        "inputs": [str(clip), str(image)], "out_dir": str(out), "model_id": "fake",
        "formats": ["prores4444", "matte"],
    })  # fmt: skip
    assert not result.get("isError"), result
    content = result["structuredContent"]
    assert content["failed"] == [], content
    assert [r["frames"] for r in content["results"]] == [24, 1], content
    paths = {o["kind"]: Path(o["path"]) for o in content["results"][0]["outputs"]}
    for job in content["results"]:
        for output in job["outputs"]:
            assert Path(output["path"]).is_file(), output
    expected = harness.fake_matte(clip)
    harness.check_mov(paths["prores4444"], expected)
    harness.check_matte(paths["matte"], expected)


def test_missing_input_is_a_tool_error(server, tmp_path):
    result = call(server, "remove_background", {
        "inputs": [str(tmp_path / "nope.mp4")], "out_dir": str(tmp_path / "out"), "model_id": "fake",
    })  # fmt: skip
    assert result.get("isError") is True, result
    assert "nope.mp4" in result["content"][0]["text"], result


def test_server_exits_when_stdin_closes(server):
    assert server.close() == 0

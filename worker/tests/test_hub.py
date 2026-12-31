"""models.search, models.inspect and `hf:` ids, with the Hub faked."""

import ast
import io
import itertools
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import huggingface_hub
import nobg
import pytest
from huggingface_hub import errors

from auto_nobg_worker import hub, models, pipeline
from auto_nobg_worker.__main__ import Server
from auto_nobg_worker.protocol import ErrorKind, WorkerError, parse_search


def info(repo, tags, downloads=0, gated: bool | str = False, **extra):
    return SimpleNamespace(
        id=repo,
        tags=tags,
        downloads=downloads,
        likes=1,
        pipeline_tag="image-segmentation",
        gated=gated,
        last_modified=datetime(2026, 10, 1, 12, tzinfo=timezone.utc),
        **extra,
    )


REPOS = [
    info("a/plain", ["birefnet"], downloads=900),
    info("b/verified", ["nobg-birefnet", "nobg"], downloads=5),
    info("c/sam", ["sam3"], downloads=1000, gated="manual"),
    info("d/other", ["resnet"], downloads=5000),
]


BIREFNET = {"embed_dim": 192, "depths": [2, 2, 18, 2]}
SAM3_NOBG = {"vision_hidden_size": 1024, "default_prompt": "object"}
ORIGINAL = {
    "architectures": ["BiRefNet"],
    "auto_map": {"AutoModelForImageSegmentation": "birefnet.BiRefNet"},
}
CONFIGS: dict[str, object] = {
    "a/plain": ORIGINAL,
    "b/verified": BIREFNET,
    "c/sam": {"model_type": "sam3_video"},
    "d/other": {"model_type": "resnet"},
}


def http_error(kind, status):
    return kind("nope", response=SimpleNamespace(status_code=status, headers={}, request=None))


class FakeApi:
    calls: ClassVar[list[dict]] = []
    error: Exception | None = None

    def list_models(self, **kwargs):
        FakeApi.calls.append(kwargs)
        if FakeApi.error:
            raise FakeApi.error
        tag, author = kwargs["filter"], kwargs["author"]
        found = [
            r
            for r in REPOS
            if (tag is None or tag in r.tags) and author in (None, r.id.split("/")[0])
        ]
        return sorted(found, key=lambda r: -r.downloads)[: kwargs["limit"]]

    def model_info(self, repo, **kwargs):
        if FakeApi.error:
            raise FakeApi.error
        found = next(r for r in REPOS if r.id == repo)
        files = [("model.safetensors", 100), ("config.json", 1), ("sam3.pt", 999)]
        found = SimpleNamespace(**vars(found))
        found.siblings = [SimpleNamespace(rfilename=n, size=s) for n, s in files]
        found.card_data = {"license": "mit"}
        return found


@pytest.fixture(autouse=True)
def fake_hub(monkeypatch, tmp_path):
    FakeApi.calls, FakeApi.error = [], None
    monkeypatch.setattr(huggingface_hub, "HfApi", FakeApi)
    configs = dict(CONFIGS)
    serial = itertools.count()

    def download(repo, filename, **kwargs):
        config = configs[repo] if filename == "config.json" else {}
        if isinstance(config, Exception):
            raise config
        # A new file per call: concurrent checks of one repo must not share it.
        path = tmp_path / f"{next(serial)}-{repo.replace('/', '--')}-{filename}"
        path.write_text(config if isinstance(config, str) else json.dumps(config), "utf-8")
        return str(path)

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", download)
    card = SimpleNamespace(text="# Title\n\n![x](y.png)\n\nCuts **out** [things](u) well.\n")
    monkeypatch.setattr(huggingface_hub.ModelCard, "load", lambda *a, **k: card)
    return configs


FILES = ["config.json", "model.safetensors"]


@pytest.mark.parametrize(
    ("config", "tags", "compat", "loader", "reason"),
    [
        (BIREFNET, ["nobg-birefnet"], "verified", "auto", None),
        (BIREFNET, ["birefnet"], "compatible", "auto", None),
        (BIREFNET, ["nobg-sam3"], "compatible", "auto", None),
        (ORIGINAL, ["birefnet"], "incompatible", None, "original BiRefNet format (remote code)"),
        ({"model_type": "sam3"}, ["sam3"], "compatible", "sam3", None),
        ({"model_type": "sam3_video"}, [], "compatible", "sam3", None),
        (SAM3_NOBG, ["nobg-sam3"], "verified", "sam3", None),
        ({"model_type": "swin"}, ["birefnet"], "incompatible", None, "model_type 'swin'"),
        ({"auto_map": {"AutoModel": "x.Y"}}, [], "incompatible", None, "remote-code"),
        ({"embed_dim": 1}, ["birefnet"], "incompatible", None, "no nobg BiRefNet or SAM3"),
        ("not json", ["birefnet"], "incompatible", None, "not a JSON object"),
        ("[]", ["birefnet"], "incompatible", None, "not a JSON object"),
    ],
)
def test_check(fake_hub, config, tags, compat, loader, reason):
    fake_hub["a/plain"] = config
    result = hub.check("a/plain", tags, FILES)
    assert (result.compat, result.loader) == (compat, loader)
    assert result.reason is None if reason is None else reason in (result.reason or "")


def test_check_needs_safetensors_weights():
    result = hub.check("b/verified", [], ["config.json", "model.tflite"])
    assert (result.compat, result.reason) == ("incompatible", "no model.safetensors in the repo")


UNREADABLE = [
    (http_error(errors.GatedRepoError, 401), "gated", True),
    (http_error(errors.HfHubHTTPError, 403), "gated", True),
]


def test_check_without_a_config_json_is_incompatible(fake_hub):
    fake_hub["a/plain"] = http_error(errors.RemoteEntryNotFoundError, 404)
    result = hub.check("a/plain", ["birefnet"], FILES)
    assert (result.compat, result.reason) == ("incompatible", "no config.json in the repo")


@pytest.mark.parametrize(("error", "reason", "blocked"), UNREADABLE)
def test_check_without_a_config(fake_hub, error, reason, blocked):
    fake_hub["a/plain"] = error
    result = hub.check("a/plain", ["birefnet"], FILES)
    assert (result.compat, result.blocked) == ("unknown", blocked)
    assert reason in (result.reason or "")


def nobg_local_architecture():
    """nobg's own detector. Its module imports ComfyUI, so take just the function."""
    source = (Path(nobg.__file__).parent / "comfyui" / "nodes.py").read_text("utf-8")
    functions = (n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef))
    function = next(n for n in functions if n.name == "_local_architecture")
    namespace: dict = {"Any": Any}
    exec(compile(ast.Module([function], []), "nodes.py", "exec"), namespace)
    return namespace["_local_architecture"]


def test_architecture_agrees_with_nobg():
    local_architecture = nobg_local_architecture()
    for config in [BIREFNET, SAM3_NOBG, ORIGINAL, {"model_type": "sam3"}, {"model_type": "x"}]:
        try:
            expected = local_architecture("unused", config)
        except ValueError:
            expected = None
        assert hub.architecture(config) == {"birefnet": "auto"}.get(expected or "", expected)


def test_tags_mirror_nobg():
    from nobg import auto

    assert (hub.BIREFNET_TAGS, hub.SAM3_TAGS) == (auto.BIREFNET_TAGS, auto.SAM3_TAGS)


@pytest.mark.parametrize(
    ("tags", "expected"),
    [
        (["nobg-birefnet"], ("auto", "verified")),
        (["birefnet"], ("auto", "likely")),
        (["nobg-sam3"], ("sam3", "verified")),
        (["sam3"], ("sam3", "likely")),
        (["sam3", "birefnet"], ("auto", "likely")),
        (["BiRefNet"], (None, "unknown")),
    ],
)
def test_compatibility(tags, expected):
    assert hub.compatibility(tags) == expected


def test_compatible_search_merges_and_sorts():
    result = hub.search("x", 20, True, False)
    assert [r["repo"] for r in result["results"]] == ["b/verified", "c/sam", "a/plain"]
    assert result["results"][1] == {
        "repo": "c/sam",
        "model_id": "hf:c/sam",
        "downloads": 1000,
        "likes": 1,
        "tags": ["sam3"],
        "pipeline_tag": "image-segmentation",
        "gated": True,
        "loader": "sam3",
        "compat": "likely",
        "reason": None,
        "prompts": True,
        "last_modified": "2026-10-01T12:00:00Z",
    }


def repos(result):
    return [r["repo"] for r in result["results"]]


def test_search_everything_and_empty_query():
    assert repos(hub.search("x", 2, False, False)) == ["b/verified", "c/sam"]
    assert "d/other" in repos(hub.search("x", 20, False, False))
    assert "d/other" not in repos(hub.search("", 20, False, False))


@pytest.mark.parametrize(
    "own",
    [
        info("e/tagged", ["nobg-birefnet"], downloads=1),
        info("nobg/untagged", [], downloads=1),
        info("feyninc/untagged", [], downloads=1),
    ],
    ids=lambda r: r.id,
)
@pytest.mark.parametrize("only_compatible", [True, False])
def test_search_finds_nobg_repos_behind_more_popular_ones(
    monkeypatch, fake_hub, own, only_compatible
):
    popular = [info(f"p/{n}", ["birefnet"], downloads=1000 + n) for n in range(150)]
    monkeypatch.setitem(globals(), "REPOS", [*popular, own])
    fake_hub.update({r.id: ORIGINAL for r in popular})
    fake_hub[own.id] = BIREFNET
    assert repos(hub.search("x", 20, only_compatible, True))[0] == own.id


def test_compatible_search_drops_incompatible_before_the_limit(monkeypatch, fake_hub):
    popular = [info(f"p/{n}", ["birefnet"], downloads=1000 + n) for n in range(30)]
    loadable = info("q/loads", ["birefnet"], downloads=1)
    monkeypatch.setitem(globals(), "REPOS", [*popular, loadable])
    fake_hub.update({r.id: ORIGINAL for r in popular})
    fake_hub["q/loads"] = BIREFNET
    assert outcomes(hub.search("x", 20, True, True)) == [("q/loads", "compatible")]


def test_listed_repo_without_a_config_needs_no_request(monkeypatch):
    bare = info("a/bare", ["birefnet"], siblings=[SimpleNamespace(rfilename="model.onnx")])
    monkeypatch.setitem(globals(), "REPOS", [bare])
    [row] = hub.search("x", 20, False, True)["results"]  # a request would raise KeyError
    assert (row["compat"], row["reason"]) == ("incompatible", "no config.json in the repo")
    assert hub.search("x", 20, True, True)["results"] == []


def test_search_checks_the_listed_commit(monkeypatch):
    monkeypatch.setitem(globals(), "REPOS", [info("b/verified", ["birefnet"], sha="f" * 40)])
    download = huggingface_hub.hf_hub_download
    revisions = []

    def recording(repo, filename, **kwargs):
        revisions.append(kwargs["revision"])
        return download(repo, filename, **kwargs)

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", recording)
    hub.search("x", 20, True, True)
    assert revisions == ["f" * 40]


def outcomes(result):
    return [(r["repo"], r["compat"]) for r in result["results"]]


def test_checked_search_hides_or_sinks_incompatible():
    loadable = [("b/verified", "verified"), ("c/sam", "compatible")]
    assert outcomes(hub.search("x", 20, True, True)) == loadable
    assert outcomes(hub.search("x", 20, False, True)) == [
        *loadable,
        ("d/other", "incompatible"),
        ("a/plain", "incompatible"),
    ]


def test_check_limit_leaves_the_rest_on_tags():
    # nobg's own repos are checked first.
    assert outcomes(hub.search("x", 20, True, True, check_limit=1)) == [
        ("b/verified", "verified"),
        ("c/sam", "likely"),
        ("a/plain", "likely"),
    ]


@pytest.mark.parametrize(
    ("params", "checked_to"), [({"limit": 37}, None), ({}, None), ({"check_limit": 3}, 3)]
)
def test_check_limit_defaults_to_every_candidate(params, checked_to):
    assert parse_search(params)[4] == checked_to


def test_one_broken_or_stuck_repo_only_loses_its_own_answer(monkeypatch):
    release = threading.Event()
    download = huggingface_hub.hf_hub_download

    def flaky(repo, filename, **kwargs):
        if repo == "c/sam":
            release.wait(5)
        if repo == "a/plain":
            raise ConnectionError("reset")
        return download(repo, filename, **kwargs)

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", flaky)
    monkeypatch.setattr(hub, "CHECK_BUDGET_S", 0.5)
    rows = {r["repo"]: r for r in hub.search("x", 20, True, True)["results"]}
    release.set()
    assert rows["b/verified"]["compat"] == "verified"
    assert rows["c/sam"]["reason"] == "compatibility check timed out"
    assert rows["a/plain"]["reason"] == "compatibility check failed: reset"


def test_inspect():
    result = hub.inspect("a/plain", models.weight_size)
    assert (result["size_bytes"], result["license"]) == (101, "mit")
    assert result["description"] == "Cuts out things well."
    assert (result["compat"], result["loader"]) == ("incompatible", None)


def test_hub_ids():
    spec = models.get_model("hf:c/sam")
    assert (spec.hf_repo, spec.loader, spec.prompts, spec.gated) == ("c/sam", "sam3", True, True)


@pytest.mark.parametrize(
    ("repo", "reason"), [("a/plain", "original BiRefNet"), ("d/other", "model_type 'resnet'")]
)
@pytest.mark.parametrize("method", ["models.pull", "job.run"])
def test_incompatible_hub_ids_fail_before_any_download(monkeypatch, repo, reason, method):
    def never(*args, **kwargs):
        raise AssertionError("downloaded weights")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", never)
    params: dict = {"model_id": f"hf:{repo}"}
    if method == "job.run":
        output = {"kind": "matte", "pix_fmt": "gray", "path": "m.mov", "encode_argv": ["x"]}
        params |= {"job_id": "j", "width": 2, "height": 2}
        params |= {"decode_argv": ["x"], "outputs": [output]}
    error = serve((method, params))[1]["error"]
    assert error["data"]["kind"] == "MODEL_UNKNOWN"
    assert error["message"].startswith(f"{repo}: ") and reason in error["message"]


def test_gated_hub_id_without_access_goes_by_tags(fake_hub):
    fake_hub["c/sam"] = http_error(errors.GatedRepoError, 401)
    assert models.get_model("hf:c/sam").loader == "sam3"


def test_hub_id_without_a_config_is_unknown(fake_hub):
    fake_hub["a/plain"] = http_error(errors.RemoteEntryNotFoundError, 404)
    with pytest.raises(WorkerError, match=r"no config\.json") as error:
        models.get_model("hf:a/plain")
    assert error.value.kind is ErrorKind.MODEL_UNKNOWN


@pytest.mark.parametrize("bad", ["hf:", "hf:noslash", "hf:../etc", "hf:a/b/c", "hf:C:/x"])
def test_hub_ids_are_never_paths(bad):
    with pytest.raises(WorkerError) as error:
        models.get_model(bad)
    assert error.value.kind is ErrorKind.BAD_REQUEST


def test_hub_id_offline_uses_the_cached_card(monkeypatch, fake_hub):
    fake_hub["a/plain"] = BIREFNET
    FakeApi.error = ConnectionError("offline")
    card = SimpleNamespace(data={"tags": ["nobg"], "library_name": "birefnet"})
    monkeypatch.setattr(huggingface_hub.ModelCard, "load", lambda *a, **k: card)
    monkeypatch.setattr(huggingface_hub, "try_to_load_from_cache", lambda *a: "README.md")
    assert models.get_model("hf:a/plain").loader == "auto"
    monkeypatch.setattr(huggingface_hub, "try_to_load_from_cache", lambda *a: None)
    with pytest.raises(ConnectionError):
        models.get_model("hf:a/plain")


def test_missing_repo_is_unknown_not_gated():
    class RepositoryNotFoundError(Exception):
        response = SimpleNamespace(status_code=401)

    error = pipeline.classify(RepositoryNotFoundError("nope"), "hf:a/b")
    assert error.kind is ErrorKind.MODEL_UNKNOWN


def serve(*requests):
    out = io.BytesIO()
    lines = [
        json.dumps({"jsonrpc": "2.0", "id": i, "method": m, "params": p})
        for i, (m, p) in enumerate(requests, 1)
    ]
    Server(out).serve(io.BytesIO("\n".join(lines).encode()))
    return {m["id"]: m for m in map(json.loads, out.getvalue().splitlines())}


def test_rpc_methods():
    replies = serve(
        ("models.search", {"query": "x", "limit": 1}),
        ("models.inspect", {"repo": "b/verified"}),
        ("models.search", {"limit": 51}),
    )
    assert replies[1]["result"]["results"][0]["model_id"] == "hf:b/verified"
    assert replies[2]["result"]["compat"] == "verified"
    assert replies[3]["error"]["data"]["kind"] == "BAD_REQUEST"


def test_rpc_network_error():
    import httpx2

    FakeApi.error = httpx2.ConnectError("refused")
    replies = serve(("models.search", {"query": "x"}), ("models.inspect", {"repo": "a/plain"}))
    assert {r["error"]["data"]["kind"] for r in replies.values()} == {"DOWNLOAD_FAILED"}


def test_slow_search_does_not_block_reading(monkeypatch):
    cancel_answered = threading.Event()

    def stuck(self, **kwargs):
        assert cancel_answered.wait(5), "the reader waited for the search"
        return []

    monkeypatch.setattr(FakeApi, "list_models", stuck)

    class Out(io.BytesIO):
        def write(self, data):
            if b'"cancelled"' in bytes(data):
                cancel_answered.set()
            return super().write(data)

    requests = [(1, "models.search", {}), (2, "job.cancel", {"job_id": "j"})]
    lines = [{"jsonrpc": "2.0", "id": i, "method": m, "params": p} for i, m, p in requests]
    out = Out()
    Server(out).serve(io.BytesIO("\n".join(map(json.dumps, lines)).encode()))
    assert [json.loads(x)["id"] for x in out.getvalue().splitlines()] == [2, 1]

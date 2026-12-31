"""Hugging Face Hub search, and the rules that decide what nobg can load."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Collection
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .protocol import ErrorKind, WorkerError

# The tags `nobg.AutoModel` dispatches on (nobg/auto.py), in its order of precedence.
BIREFNET_TAGS = ("nobg-birefnet", "birefnet")
SAM3_TAGS = ("nobg-sam3", "sam3")

CHECK_WORKERS = 8
CHECK_TIMEOUT_S = 10.0  # per request
CHECK_BUDGET_S = 10.0  # for all the config checks of one search
POOL_PER_QUERY = 100
# Their repos are candidates however few downloads they have.
NOBG_AUTHORS = ("nobg", "feyninc")
_COMPAT_RANK = {"verified": 0, "compatible": 1, "likely": 2, "unknown": 3, "incompatible": 4}
# Per loader: the config fields of nobg's flat format (nobg/comfyui/nodes.py,
# `_local_architecture`) and the tag nobg's own repos carry.
_FIELDS = {"sam3": ("vision_hidden_size", "default_prompt"), "auto": ("embed_dim", "depths")}
_NOBG_TAG = {"auto": BIREFNET_TAGS[0], "sam3": SAM3_TAGS[0]}
_SAM3_MODEL_TYPES = ("sam3", "sam3_video")
_ORIGINAL_BIREFNET = (
    "original BiRefNet format (remote code), not nobg format; "
    "convert with nobg's re-parameterize tool"
)
log = logging.getLogger("auto_nobg_worker")
_REPO = re.compile(r"[A-Za-z0-9][\w.-]*/[\w.-]+")


def check_repo(repo: str) -> str:
    """Reject anything that is not `owner/name`, so it can't be read as a local path."""
    if not _REPO.fullmatch(repo) or ".." in repo:
        raise WorkerError(ErrorKind.BAD_REQUEST, f"not a Hugging Face repo id: {repo}")
    return repo


def compatibility(tags: list[str]) -> tuple[str | None, str]:
    """(loader, compat) for a repo with these Hub tags."""
    if any(t in tags for t in BIREFNET_TAGS):
        loader = "auto"
    elif any(t in tags for t in SAM3_TAGS):
        loader = "sam3"
    else:
        return None, "unknown"
    verified = BIREFNET_TAGS[0] in tags or SAM3_TAGS[0] in tags
    return loader, "verified" if verified else "likely"


@dataclass(frozen=True)
class Check:
    """What a repo's config.json says about loading it."""

    compat: str
    reason: str | None = None
    loader: str | None = None  # set when nobg can load it
    blocked: bool = False  # gated, so the config could not be read


def architecture(config: dict[str, Any]) -> str | None:
    """The loader for a config.json, mirroring nobg's local-architecture detection."""
    model_type = config.get("model_type")
    if model_type is not None:
        return "sam3" if model_type in _SAM3_MODEL_TYPES else None
    return next((k for k, fields in _FIELDS.items() if all(f in config for f in fields)), None)


def _why_not(config: dict[str, Any]) -> str:
    model_type = config.get("model_type")
    if "auto_map" in config:
        named = json.dumps([config["auto_map"], config.get("architectures")]).lower()
        if "birefnet" in named:
            return _ORIGINAL_BIREFNET
        return "remote-code checkpoint, not nobg format"
    if model_type is not None:
        return f"model_type {model_type!r} is not a SAM3 or nobg BiRefNet checkpoint"
    return "config.json has no nobg BiRefNet or SAM3 architecture fields"


def check(
    repo: str, tags: list[str], files: Collection[str] | None, revision: str | None = None
) -> Check:
    """Judge a repo from config.json alone, a small download that lands in the HF cache.

    `files` is the repo's file list, or None when the Hub is unreachable. With a commit
    hash as `revision`, a cached config is read without any request. Network errors
    propagate.
    """
    from huggingface_hub import errors, hf_hub_download

    try:
        path = hf_hub_download(repo, "config.json", revision=revision, etag_timeout=CHECK_TIMEOUT_S)
    except errors.RemoteEntryNotFoundError:
        return Check("incompatible", "no config.json in the repo")
    except errors.HfHubHTTPError as exc:
        status = getattr(exc.response, "status_code", None)
        if not isinstance(exc, errors.GatedRepoError) and status not in (401, 403):
            raise
        reason = f"gated: accept the license at https://huggingface.co/{repo} and set HF_TOKEN"
        return Check("unknown", reason, blocked=True)
    try:
        config = json.loads(Path(path).read_text(encoding="utf-8"))
    except ValueError:
        config = None
    if not isinstance(config, dict):
        return Check("incompatible", "config.json is not a JSON object")
    loader = architecture(config)
    if loader is None:
        return Check("incompatible", _why_not(config))
    if files is not None and "model.safetensors" not in files:
        return Check("incompatible", "no model.safetensors in the repo")
    return Check("verified" if _NOBG_TAG[loader] in tags else "compatible", loader=loader)


def _files(info: Any) -> list[str] | None:
    siblings = getattr(info, "siblings", None)
    return None if siblings is None else [s.rfilename for s in siblings]


def _row(info: Any, checked: Check | None = None) -> dict[str, Any]:
    """A search row. Without `checked`, `compat` and `loader` are guesses from the tags."""
    tags = list(info.tags or [])
    loader, compat = compatibility(tags)
    reason = None
    if checked:
        compat, reason = checked.compat, checked.reason
        if compat != "unknown":
            loader = checked.loader
    modified = info.last_modified
    return {
        "repo": info.id,
        "model_id": f"hf:{info.id}",
        "downloads": info.downloads or 0,
        "likes": info.likes or 0,
        "tags": tags,
        "pipeline_tag": info.pipeline_tag,
        "gated": bool(info.gated),
        "loader": loader,
        "compat": compat,
        "reason": reason,
        "prompts": loader == "sam3",
        "last_modified": modified.strftime("%Y-%m-%dT%H:%M:%SZ") if modified else None,
    }


def _check_listed(info: Any) -> Check:
    """`check` for a repo as `list_models` described it."""
    files = _files(info)
    if files is not None and "config.json" not in files:
        return Check("incompatible", "no config.json in the repo")  # no request needed
    return check(info.id, list(info.tags or []), files, getattr(info, "sha", None))


def _check_all(infos: list[Any]) -> list[Check]:
    """`check` for several repos at once, within CHECK_BUDGET_S in total.

    One slow or broken repo only loses its own answer. Checks start in the order given.
    """
    pool = ThreadPoolExecutor(CHECK_WORKERS, thread_name_prefix="compat")
    futures = [pool.submit(_check_listed, i) for i in infos]
    done, _ = wait(futures, timeout=CHECK_BUDGET_S)
    pool.shutdown(wait=False, cancel_futures=True)
    checks = []
    for info, future in zip(infos, futures, strict=True):
        if future not in done:
            checks.append(Check("unknown", "compatibility check timed out"))
        elif error := future.exception():
            log.warning("could not check %s: %s", info.id, error)
            checks.append(Check("unknown", f"compatibility check failed: {error}"))
        else:
            checks.append(future.result())
    return checks


def _rank(row: dict[str, Any]) -> tuple[int, int]:
    return _COMPAT_RANK[row["compat"]], -row["downloads"]


def _from_nobg(info: Any) -> bool:
    tags = info.tags or []
    own_tag = BIREFNET_TAGS[0] in tags or SAM3_TAGS[0] in tags
    return own_tag or info.id.split("/")[0] in NOBG_AUTHORS


def _candidates(query: str, only_compatible: bool, expand: list[Any]) -> list[Any]:
    """The repos a search ranks, nobg's own first, then by downloads.

    Far more than `limit`: most of the most-downloaded tagged repos do not load.
    """
    from huggingface_hub import HfApi

    api = HfApi()
    # An empty query lists compatible models, not the whole Hub.
    if only_compatible or not query:
        tags: list[str | None] = [*BIREFNET_TAGS, *SAM3_TAGS]
    else:
        tags = [None, BIREFNET_TAGS[0], SAM3_TAGS[0]]
    queries: list[tuple[str | None, str | None]] = [(tag, None) for tag in tags]
    queries += [(None, author) for author in NOBG_AUTHORS]

    def listing(tag_author: tuple[str | None, str | None]) -> list[Any]:
        tag, author = tag_author
        found = api.list_models(
            search=query or None,
            filter=tag,
            author=author,
            sort="downloads",
            limit=POOL_PER_QUERY,
            expand=expand,
        )
        return list(found)

    with ThreadPoolExecutor(CHECK_WORKERS, thread_name_prefix="list") as pool:
        found = {info.id: info for page in pool.map(listing, queries) for info in page}
    return sorted(found.values(), key=lambda i: (not _from_nobg(i), -(i.downloads or 0)))


def search(
    query: str,
    limit: int,
    only_compatible: bool,
    check_configs: bool,
    check_limit: int | None = None,
) -> dict[str, Any]:
    """The best `limit` candidates. `check_configs` also reads the config of the first
    `check_limit` candidates, which is all of them when it is None."""
    expand: list[Any] = ["downloads", "likes", "tags", "pipeline_tag", "gated", "lastModified"]
    if check_configs:
        expand += ["siblings", "sha"]
    infos = _candidates(query, only_compatible, expand)
    checked = _check_all(infos[:check_limit]) if check_configs else []
    rows = [*map(_row, infos, checked), *map(_row, infos[len(checked) :])]
    if only_compatible:
        rows = [r for r in rows if r["compat"] != "incompatible"]
    return {"query": query, "results": sorted(rows, key=_rank)[:limit]}


def first_paragraph(card: str) -> str | None:
    """The first paragraph of prose in a model card body, as plain text."""
    card = re.sub(r"```.*?```|<!--.*?-->", "", card, flags=re.DOTALL)
    for block in re.split(r"\n\s*\n", card):
        text = re.sub(r"!\[[^\]]*\]\([^)]*\)|<[^>]+>", "", block)
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
        lines = [line.strip() for line in text.splitlines()]
        prose = [x for x in lines if x and not x.startswith(("#", "|", "---", "===", "[!"))]
        joined = re.sub(r"[*_`]{1,3}|^>\s*", "", " ".join(prose)).strip()
        if re.search(r"[A-Za-z]{3}.*\s.*[A-Za-z]{3}", joined):
            return joined
    return None


def _description(repo: str) -> str | None:
    from huggingface_hub import ModelCard

    try:
        return first_paragraph(ModelCard.load(repo).text)
    except Exception:  # a missing or malformed card only costs the description
        return None


def inspect(repo: str, weight_size: Any) -> dict[str, Any]:
    """One checked search row plus size, license and description. Downloads no weights.

    `weight_size` sums the files a pull would fetch from the repo's file list.
    """
    from huggingface_hub import HfApi

    info = HfApi().model_info(check_repo(repo), files_metadata=True, timeout=10)
    row = _row(info, check(repo, list(info.tags or []), _files(info)))
    license_name = info.card_data.get("license") if info.card_data else None
    if license_name is None:
        license_name = next(
            (t.removeprefix("license:") for t in row["tags"] if t.startswith("license:")), None
        )
    return {
        **row,
        "size_bytes": weight_size(info.siblings or []),
        "license": license_name,
        "description": _description(repo),
    }

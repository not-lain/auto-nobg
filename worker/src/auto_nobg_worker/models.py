"""Model ids (models.json and `hf:` repos), cache status and weight downloads."""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

from . import hub
from .protocol import ErrorKind, WorkerError

HUB_PREFIX = "hf:"
# What the engines load. Skips extras such as facebook/sam3's 3.4 GB sam3.pt.
# The card holds the tags that resolve an `hf:` id offline.
WEIGHT_PATTERNS = ["*.json", "*.txt", "model*.safetensors", "README.md"]
REQUIRED_FILES = ("config.json", "model.safetensors")


@dataclass(frozen=True)
class ModelSpec:
    id: str
    hf_repo: str
    loader: str
    gated: bool
    prompts: bool


def registry_path() -> Path:
    override = os.environ.get("AUTONOBG_MODELS_JSON")
    return Path(override) if override else Path(__file__).resolve().parents[3] / "models.json"


def load_registry() -> dict[str, ModelSpec]:
    raw = json.loads(registry_path().read_text(encoding="utf-8"))
    return {
        m["id"]: ModelSpec(m["id"], m["hf_repo"], m["loader"], m["gated"], m["prompts"])
        for m in raw["models"]
    }


def get_model(model_id: str) -> ModelSpec:
    if model_id.startswith(HUB_PREFIX):
        return _hub_model(model_id)
    spec = load_registry().get(model_id)
    allow_fake = os.environ.get("AUTONOBG_ALLOW_FAKE") == "1"
    if spec is None or (spec.loader == "fake" and not allow_fake):
        raise WorkerError(ErrorKind.MODEL_UNKNOWN, f"unknown model: {model_id}")
    return spec


def repo_of(model_id: str) -> str:
    """The repo behind an id, without asking the Hub."""
    if model_id.startswith(HUB_PREFIX):
        return model_id.removeprefix(HUB_PREFIX)
    spec = load_registry().get(model_id)
    return spec.hf_repo if spec else model_id


def _hub_info(repo: str) -> tuple[list[str], bool, list[str] | None]:
    """(tags, gated, file names) from the Hub.

    When it is unreachable, the tags come from the cached model card and the file names
    are unknown (None).
    """
    import httpx2
    from huggingface_hub import HfApi, ModelCard, hf_hub_download, try_to_load_from_cache

    try:
        info = HfApi().model_info(repo, timeout=10)
    except (ConnectionError, httpx2.TransportError):
        card = try_to_load_from_cache(repo, "README.md")
        if not isinstance(card, str):
            raise
        data = ModelCard.load(card).data
        tags = [*(data.get("tags") or []), *filter(None, [data.get("library_name")])]
        return tags, False, None
    with contextlib.suppress(Exception):  # only needed for a later offline run
        hf_hub_download(repo, "README.md")
    files = None if info.siblings is None else [s.rfilename for s in info.siblings]
    return list(info.tags or []), bool(info.gated), files


def _hub_model(model_id: str) -> ModelSpec:
    repo = hub.check_repo(model_id.removeprefix(HUB_PREFIX))
    tags, gated, files = _hub_info(repo)
    checked = hub.check(repo, tags, files)
    # A gated config can't be read: go by the tags, the download reports MODEL_GATED.
    loader = hub.compatibility(tags)[0] if checked.blocked else checked.loader
    if loader is None:
        raise WorkerError(ErrorKind.MODEL_UNKNOWN, f"{repo}: {checked.reason}")
    return ModelSpec(model_id, repo, loader, gated, loader == "sam3")


def _is_weight_file(name: str) -> bool:
    return any(fnmatch(name, p) for p in WEIGHT_PATTERNS)


def weight_size(siblings: list[Any]) -> int | None:
    """Bytes a pull would fetch, from a `model_info(files_metadata=True)` file list."""
    sizes = [s.size or 0 for s in siblings if _is_weight_file(s.rfilename)]
    return sum(sizes) if sizes else None


def _cached_size(repo: str) -> int | None:
    """Bytes of the cached weights, or None when the model is not fully downloaded."""
    from huggingface_hub import try_to_load_from_cache

    paths = [try_to_load_from_cache(repo, name) for name in REQUIRED_FILES]
    if not all(isinstance(p, str) for p in paths):
        return None
    snapshot = Path(str(paths[0])).parent
    return sum(
        f.stat().st_size for f in snapshot.iterdir() if f.is_file() and _is_weight_file(f.name)
    )


def _remote_size(repo: str) -> int | None:
    from huggingface_hub import HfApi

    info = HfApi().model_info(repo, files_metadata=True, timeout=10)
    return weight_size(info.siblings or [])


def status(model_id: str) -> dict[str, Any]:
    spec = get_model(model_id)
    if spec.loader == "fake":
        downloaded, size = True, 0
    else:
        size = _cached_size(spec.hf_repo)
        downloaded = size is not None
        if not downloaded:
            try:
                size = _remote_size(spec.hf_repo)
            except Exception:  # the size is optional, offline is a normal state here
                size = None
    return {"model_id": model_id, "downloaded": downloaded, "gated": spec.gated, "size_bytes": size}


def is_cached(spec: ModelSpec) -> bool:
    return spec.loader == "fake" or _cached_size(spec.hf_repo) is not None


def pull(model_id: str, on_progress: Callable[[int, int | None], None]) -> dict[str, Any]:
    """Download the weights. `on_progress(done_bytes, total_bytes)`."""
    download(get_model(model_id), on_progress)
    return {"model_id": model_id, "downloaded": True}


def download(spec: ModelSpec, on_progress: Callable[[int, int | None], None]) -> None:
    if spec.loader != "fake":
        from huggingface_hub import snapshot_download
        from tqdm.auto import tqdm

        total = _remote_size(spec.hf_repo)
        on_progress(0, total)

        class ByteProgress(tqdm):
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                kwargs.pop("name", None)
                # The hub also opens a file-count bar and a network-transfer bar.
                # Only the bytes-written bar matches `total`.
                self._bytes = (
                    kwargs.get("unit") == "B" and kwargs.get("desc") != "Downloading bytes"
                )
                super().__init__(*args, **{**kwargs, "disable": False})

            def update(self, n: float | None = 1) -> bool | None:
                result = super().update(n)
                if self._bytes:
                    on_progress(min(int(self.n), total or int(self.n)), total)
                return result

            def display(self, *args: Any, **kwargs: Any) -> None:
                pass  # progress goes over the protocol, not to the terminal

        snapshot_download(spec.hf_repo, allow_patterns=WEIGHT_PATTERNS, tqdm_class=ByteProgress)
        if total is not None:
            on_progress(total, total)

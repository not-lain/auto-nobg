"""Matting engines, keyed by the `loader` field of models.json."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np

from .devices import use_half
from .protocol import ErrorKind, WorkerError


class Engine(Protocol):
    def alpha(self, frames: np.ndarray) -> np.ndarray:
        """uint8 RGB frames [B, H, W, 3] -> uint8 mattes [B, H, W]."""
        ...


@dataclass(frozen=True)
class EngineOptions:
    device: str
    half: bool
    batch_size: int
    prompt: str | None


class FakeEngine:
    def alpha(self, frames: np.ndarray) -> np.ndarray:
        luma = frames @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
        return np.where(luma > 128, 255, 0).astype(np.uint8)


def _incompatible(repo: str, detail: str) -> WorkerError:
    message = f"{repo}'s weights are not in nobg format"
    return WorkerError(ErrorKind.MODEL_UNKNOWN, message, detail)


class NobgEngine:
    def __init__(self, hf_repo: str, options: EngineOptions) -> None:
        from nobg import BiRefNet

        # strict: by default a repo in another layout loads "fine" and keeps random weights.
        try:
            model = BiRefNet.from_pretrained(hf_repo, strict=True)
        except RuntimeError as exc:
            if "state_dict" not in str(exc):
                raise
            raise _incompatible(hf_repo, str(exc)[:2000]) from exc
        self._setup(model, options)

    def _setup(self, model: Any, options: EngineOptions) -> None:
        model = model.eval().to(options.device)
        if use_half(options.half, options.device):
            model = model.half()
        self._model = model
        self._batch_size = options.batch_size
        self._process_args: tuple[Any, ...] = ()

    def alpha(self, frames: np.ndarray) -> np.ndarray:
        from PIL import Image

        mattes = self._model.process(
            [Image.fromarray(frame) for frame in frames],
            *self._process_args,
            batch_size=self._batch_size,
            return_type="alpha",
        )
        return np.stack([m.clamp(0, 1).mul(255).round().byte().numpy() for m in mattes])


class Sam3Engine(NobgEngine):
    def __init__(self, hf_repo: str, options: EngineOptions) -> None:
        self._setup(_load_sam3(hf_repo), options)
        self._process_args = (options.prompt,)


def _load_sam3(hf_repo: str) -> Any:
    """`Sam3.from_origin`, failing when any tensor was left randomly initialised.

    `from_origin` has no strict mode and only logs the counts, so read them from the log.
    """
    from nobg import Sam3

    missing: list[int] = []

    class Counts(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if str(record.msg).startswith("from_origin: injected") and record.args:
                missing.append(int(record.args[3]))  # type: ignore[index, arg-type]

    logger = logging.getLogger("nobg")
    handler, level = Counts(), logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        model = Sam3.from_origin(hf_repo)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)
    if any(missing):
        raise _incompatible(hf_repo, f"{missing[0]} tensors missing from the checkpoint")
    return model


LOADERS: dict[str, Callable[[str, EngineOptions], Engine]] = {
    "auto": NobgEngine,
    "sam3": Sam3Engine,
    "fake": lambda _repo, _options: FakeEngine(),
}

"""Wire types from docs/protocol.md: requests, job specs, error kinds, message encoding."""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any


class ErrorKind(str, Enum):
    code: int

    def __new__(cls, kind: str, code: int) -> ErrorKind:
        member = str.__new__(cls, kind)
        member._value_ = kind
        member.code = code
        return member

    PARSE_ERROR = "PARSE_ERROR", -32700
    BAD_REQUEST = "BAD_REQUEST", -32600
    METHOD_NOT_FOUND = "METHOD_NOT_FOUND", -32601
    MODEL_GATED = "MODEL_GATED", 1001
    MODEL_UNKNOWN = "MODEL_UNKNOWN", 1002
    DOWNLOAD_FAILED = "DOWNLOAD_FAILED", 1003
    FFMPEG_FAILED = "FFMPEG_FAILED", 1010
    OOM = "OOM", 1011
    CANCELLED = "CANCELLED", 1012
    BUSY = "BUSY", 1013
    INTERNAL = "INTERNAL", 1099


class WorkerError(Exception):
    def __init__(self, kind: ErrorKind, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.detail = detail

    def to_json(self) -> dict[str, Any]:
        return {
            "code": self.kind.code,
            "message": self.message,
            "data": {"kind": self.kind.value, "detail": self.detail},
        }


DEVICES = ("auto", "cuda", "mps", "cpu")
PIX_FMT_CHANNELS = {"rgba": 4, "gray": 1}


@dataclass(frozen=True)
class Request:
    id: int
    method: str
    params: dict[str, Any]


@dataclass(frozen=True)
class OutputSpec:
    kind: str
    pix_fmt: str
    path: str
    staging: str
    encode_argv: tuple[str, ...]


@dataclass(frozen=True)
class JobSpec:
    job_id: str
    model_id: str
    prompt: str | None
    device: str
    batch_size: int
    half: bool
    refine_foreground: bool
    temporal_smooth: float
    width: int
    height: int
    frames: int | None
    decode_argv: tuple[str, ...]
    outputs: tuple[OutputSpec, ...]


def _bad(message: str) -> WorkerError:
    return WorkerError(ErrorKind.BAD_REQUEST, message)


def parse_request(line: str | bytes) -> Request:
    try:
        raw = json.loads(line)
    except ValueError as exc:
        raise WorkerError(ErrorKind.PARSE_ERROR, "line is not JSON", str(exc)) from exc
    if not isinstance(raw, dict) or raw.get("jsonrpc") != "2.0":
        raise _bad("not a JSON-RPC 2.0 request")
    request_id, method, params = raw.get("id"), raw.get("method"), raw.get("params", {})
    if type(request_id) is not int:
        raise _bad("request id must be an integer")
    if not isinstance(method, str):
        raise _bad("method must be a string")
    if not isinstance(params, dict):
        raise _bad("params must be an object")
    return Request(request_id, method, params)


def require_str(params: dict[str, Any], key: str) -> str:
    value = params.get(key)
    if not isinstance(value, str) or not value:
        raise _bad(f"{key} must be a non-empty string")
    return value


def _positive_int(params: dict[str, Any], key: str) -> int:
    value = params.get(key)
    if type(value) is not int or value < 1:
        raise _bad(f"{key} must be a positive integer")
    return value


def _bool(params: dict[str, Any], key: str, default: bool) -> bool:
    value = params.get(key, default)
    if not isinstance(value, bool):
        raise _bad(f"{key} must be a boolean")
    return value


def parse_search(params: dict[str, Any]) -> tuple[str, int, bool, bool, int | None]:
    """(query, limit, only_compatible, check, check_limit) of `models.search`."""
    query = params.get("query", "")
    if not isinstance(query, str):
        raise _bad("query must be a string")
    limit = _positive_int(params, "limit") if "limit" in params else 20
    if limit > 50:
        raise _bad("limit must be at most 50")
    only_compatible = _bool(params, "only_compatible", True)
    check = _bool(params, "check", only_compatible)
    check_limit = _positive_int(params, "check_limit") if "check_limit" in params else None
    return query.strip(), limit, only_compatible, check, check_limit


def _argv(value: Any, key: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or not all(isinstance(a, str) for a in value):
        raise _bad(f"{key} must be a non-empty array of strings")
    return tuple(value)


def _output(raw: Any) -> OutputSpec:
    if not isinstance(raw, dict):
        raise _bad("each output must be an object")
    pix_fmt = require_str(raw, "pix_fmt")
    if pix_fmt not in PIX_FMT_CHANNELS:
        raise _bad(f"output pix_fmt must be one of {sorted(PIX_FMT_CHANNELS)}")
    path = require_str(raw, "path")
    encode_argv = _argv(raw.get("encode_argv"), "encode_argv")
    # An app that predates staging sends none: the encoder then writes `path` itself.
    staging = path
    if "staging" in raw:
        staging = require_str(raw, "staging")
        if encode_argv[-1] != staging:
            raise _bad("the last item of encode_argv must be staging")
        if Path(staging).suffix != Path(path).suffix:
            raise _bad("staging must have the same extension as path")
    return OutputSpec(
        kind=require_str(raw, "kind"),
        pix_fmt=pix_fmt,
        path=path,
        staging=staging,
        encode_argv=encode_argv,
    )


def parse_job(params: dict[str, Any]) -> JobSpec:
    prompt = params.get("prompt")
    if prompt is not None and not isinstance(prompt, str):
        raise _bad("prompt must be a string or null")
    device = params.get("device", "auto")
    if device not in DEVICES:
        raise _bad(f"device must be one of {list(DEVICES)}")
    smooth = params.get("temporal_smooth", 0.0)
    if type(smooth) not in (int, float) or not 0 <= smooth < 1:
        raise _bad("temporal_smooth must be a number in [0, 1)")
    outputs = params.get("outputs")
    if not isinstance(outputs, list) or not outputs:
        raise _bad("outputs must be a non-empty array")
    return JobSpec(
        job_id=require_str(params, "job_id"),
        model_id=require_str(params, "model_id"),
        prompt=prompt or None,
        device=device,
        batch_size=_positive_int(params, "batch_size") if "batch_size" in params else 1,
        half=_bool(params, "half", True),
        refine_foreground=_bool(params, "refine_foreground", False),
        temporal_smooth=float(smooth),
        width=_positive_int(params, "width"),
        height=_positive_int(params, "height"),
        frames=None if params.get("frames") is None else _positive_int(params, "frames"),
        decode_argv=_argv(params.get("decode_argv"), "decode_argv"),
        outputs=tuple(_output(o) for o in outputs),
    )


def encode_message(message: dict[str, Any]) -> bytes:
    body = {"jsonrpc": "2.0", **message}
    return (json.dumps(body, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")


def result_message(request_id: int, result: dict[str, Any]) -> dict[str, Any]:
    return {"id": request_id, "result": result}


def error_message(request_id: int | None, error: WorkerError) -> dict[str, Any]:
    return {"id": request_id, "error": error.to_json()}


def notification(method: str, params: dict[str, Any]) -> dict[str, Any]:
    return {"method": method, "params": params}

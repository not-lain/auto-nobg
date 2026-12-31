#!/usr/bin/env python3
"""Call the AutoNobg Resolve mailbox (docs/bridge.md). Pure stdlib."""

import argparse
import base64
import json
import os
import sys
import time
from pathlib import Path

PIECE_BYTES = 60_000
ACK_WAIT = 2.0
POLL = 0.05


class BridgeError(Exception):
    pass


class NotRunning(BridgeError):
    pass


def data_local() -> str:
    if sys.platform == "win32":
        return os.environ["LOCALAPPDATA"]
    home = os.path.expanduser("~")
    if sys.platform == "darwin":
        return os.path.join(home, "Library", "Application Support")
    return os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")


def mailbox_dir() -> Path:
    base = data_local()
    # Resolve's Lua file API cannot open non-ASCII Windows paths.
    if sys.platform == "win32" and not base.isascii():
        base = os.environ.get("PROGRAMDATA") or base
    return Path(base) / "com.autonobg" / "resolve-bridge"


def _pieces(body: str, level: int):
    data = body.encode("utf-8")
    false_close = b"]" + b"=" * level
    at = 0
    while len(data) - at > PIECE_BYTES:
        end = at + PIECE_BYTES
        while data[end] & 0xC0 == 0x80:
            end -= 1
        if data[at:end].endswith(false_close):
            end -= 1
        yield data[at:end].decode("utf-8")
        at = end
    yield data[at:].decode("utf-8")


def request_chunk(request_id: str, body: str) -> str:
    level = 1
    while "]" + "=" * level + "]" in body:
        level += 1
    eq = "=" * level
    parts = list(_pieces(body, level))
    if len(parts) == 1:
        return f'return {{ id = "{request_id}", body = [{eq}[{parts[0]}]{eq}] }}\n'
    lines = "".join(f"[{eq}[{p}]{eq}],\n" for p in parts)
    return f'return {{ id = "{request_id}", body = table.concat({{\n{lines}}}) }}\n'


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _read(path: Path) -> str:
    try:
        return path.read_bytes().decode("ascii", errors="replace").strip()
    except OSError:
        # Missing, or Resolve is writing it right now.
        return ""


def _remove(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


_last_id = 0


def call(func: str, params: dict | None = None, timeout: float = 180.0, directory: Path | None = None) -> dict:
    global _last_id
    box = Path(directory) if directory else mailbox_dir()
    box.mkdir(parents=True, exist_ok=True)
    _last_id = max(int(time.time() * 1000) * 1000, _last_id + 1)
    request_id = str(_last_id)
    body = json.dumps({"func": func, **(params or {})}, ensure_ascii=False, separators=(",", ":"))
    request, tmp = box / "request.lua", box / "request.lua.tmp"
    tmp.write_bytes(request_chunk(request_id, body).encode("utf-8"))
    os.replace(tmp, request)

    prefix = request_id + ":"
    started = time.monotonic()
    acked = False
    try:
        while True:
            text = _read(box / "response.txt")
            if text.startswith(prefix):
                try:
                    reply = json.loads(_decode(base64.b64decode(text[len(prefix):], validate=True)))
                except ValueError:
                    pass  # half-written
                else:
                    if isinstance(reply, dict) and reply.get("error") is True:
                        raise BridgeError(f"Resolve {func} failed: {reply.get('message')}")
                    return reply
            acked = acked or _read(box / "ack.txt") in (prefix, request_id)
            waited = time.monotonic() - started
            if not acked and waited >= ACK_WAIT:
                raise NotRunning(
                    f"no ack from Resolve within {ACK_WAIT:.0f}s (mailbox {box}). "
                    "In Resolve, run Workspace > Scripts > AutoNobg."
                )
            if waited >= timeout:
                raise BridgeError(f"Resolve did not finish {func} within {timeout:.0f}s")
            time.sleep(POLL)
    finally:
        _remove(request)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Ping the AutoNobg bridge, or call one of its handlers. "
        "Do not run it while the app is talking to Resolve: they share one request file."
    )
    parser.add_argument("--func", default="Ping", help="handler name (default: Ping)")
    parser.add_argument("--params", default="{}", help='JSON object, e.g. \'{"item_ids":["..."]}\'')
    parser.add_argument("--timeout", type=float, default=180.0, help="overall timeout in seconds")
    parser.add_argument("--dir", type=Path, help=f"mailbox folder (default: {mailbox_dir()})")
    args = parser.parse_args()
    try:
        params = json.loads(args.params)
        if not isinstance(params, dict):
            raise ValueError("--params must be a JSON object")
        reply = call(args.func, params, args.timeout, args.dir)
    except NotRunning as e:
        print(e, file=sys.stderr)
        return 2
    except (BridgeError, ValueError) as e:
        print(e, file=sys.stderr)
        return 1
    print(json.dumps(reply, indent=2, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

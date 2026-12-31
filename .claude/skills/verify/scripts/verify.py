#!/usr/bin/env python
"""Drive auto-nobg for a proof, with the app's data dirs redirected and everything logged.

    uv run --project tests/e2e python .claude/skills/verify/scripts/verify.py <command> ...

    doctor                      read-only: is this binary worth driving?
    app [--real] -- ARGS        run `autonobg ARGS`
    check SOURCE OUT_DIR        judge `--model fake` outputs, and print what ffprobe sees
    mcp [TOOL [JSON_ARGS]]      list the MCP tools, or call one
    resolve CLIP                install the script, run it in a mock Resolve, run `autonobg resolve`
    gui [click=fx,fy type=text shot ...]
                                open the window, screenshot it, drive it, close it (Windows)

Evidence lands in tests/e2e/.cache/evidence/<time>-<command>/.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / "tests" / "e2e"))

import harness  # noqa: E402


def evidence(name: str) -> Path:
    path = harness.CACHE / "evidence" / f"{datetime.now():%Y%m%d-%H%M%S-%f}-{name}"
    path.mkdir(parents=True)
    return path


def binary() -> Path:
    path, reason = harness.find_binary()
    if path is None:
        sys.exit(reason)
    return path


def logged(folder: Path, result: harness.Result) -> harness.Result:
    with (folder / "transcript.txt").open("a", encoding="utf-8") as log:
        log.write(f"{result}\n\n")
    return result


def doctor(_args) -> int:
    for tool in ("ffmpeg", "ffprobe", "uv", "luajit", "nvidia-smi"):
        print(f"{tool:11} {shutil.which(tool) or 'MISSING'}")
    path, reason = harness.find_binary()
    if path is None:
        print(reason)
        return 1
    built = path.stat().st_mtime
    print(f"binary      {path} (built {datetime.fromtimestamp(built):%F %T})")
    sources = [p for d in ("app", "core", "gui", "mcpsrv") for p in (REPO / d).rglob("*.blood")]
    newer = [p for p in sources if p.stat().st_mtime > built]
    if newer:
        print(f"STALE       {len(newer)} sources are newer than the binary, e.g. {newer[0]}")
    help_text = harness.run([path, "--help"], env=harness.app_env()).stdout
    for command in ("run", "models", "doctor", "resolve", "install-resolve-script", "mcp"):
        present = any(line.split()[:1] == [command] for line in help_text.splitlines())
        print(f"command     {command}: {'yes' if present else 'NOT IN --help'}")
    return 1 if newer else 0


# Commands that change login items outside the redirected dirs, and the flag that stops them.
UNSAFE = {
    "install-watcher": "--dry-run",
    "uninstall-watcher": "--dry-run",
    "install-resolve-script": "--no-watcher",
}


def app(args) -> int:
    needed = UNSAFE.get(args.args[0]) if args.args else None
    if needed and needed not in args.args:
        sys.exit(f"refusing `{args.args[0]}` without {needed}: it changes the user's login items")
    folder = evidence("app")
    env = harness.app_env()
    if args.real:
        env.pop("AUTONOBG_ALLOW_FAKE")
        env.pop("AUTONOBG_ACCEL")
    result = logged(folder, harness.run(
        [binary(), *args.args], env=env, timeout=harness.WORKER_TIMEOUT))  # fmt: skip
    print(result)
    print(f"evidence: {folder}")
    return result.code


def check(args) -> int:
    source, out = Path(args.source), Path(args.out_dir)
    stem = source.stem
    expected = harness.fake_matte(source)
    checks = [
        (out / f"{stem}_nobg.mov", harness.check_mov),
        (out / f"{stem}_matte.mov", harness.check_matte),
    ]
    failures, checked = [], 0
    for path, verify in checks:
        if not path.exists():
            continue
        info = harness.probe(path)
        print(path.name, {k: info[k] for k in ("codec_name", "pix_fmt", "frames", "r_frame_rate")})
        checked += 1
        try:
            verify(path, expected)
        except AssertionError as exc:
            failures.append(str(exc))
    frames = sorted((out / f"{stem}_nobg_png").glob("*.png"))
    if (out / f"{stem}_nobg.png").exists():
        frames = [out / f"{stem}_nobg.png"]
    if frames:
        print(f"png: {len(frames)} files")
        checked += 1
        try:
            harness.check_png(frames, expected)
        except AssertionError as exc:
            failures.append(str(exc))
    if not checked:
        failures.append(f"no outputs for {stem} in {out}")
    print("\n".join(failures) or f"PASS: {checked} outputs match the fake matte")
    return 1 if failures else 0


def mcp(args) -> int:
    folder = evidence("mcp")
    client = harness.McpClient([binary(), "mcp"], harness.app_env(), folder)
    try:
        client.initialize()
        if args.tool:
            params = {"name": args.tool, "arguments": json.loads(args.arguments)}
            result = client.request("tools/call", params, timeout=harness.WORKER_TIMEOUT)
        else:
            result = client.request("tools/list", {})
    finally:
        client.close()
    text = json.dumps(result, indent=2)
    (folder / "result.json").write_text(text, encoding="utf-8")
    print(text)
    print(f"evidence: {folder}")
    return 1 if result.get("isError") else 0


def resolve(args) -> int:
    folder = evidence("resolve")
    env = harness.app_env()
    clip = Path(args.clip).resolve()
    info = harness.probe(clip)
    start, end = args.source_range or (0, info["frames"])
    record = args.record_length or end - start
    script = harness.install_resolve_script(binary(), env, folder)
    mailbox = harness.data_dir_of(env) / "resolve-bridge"
    for stale in ("request.lua", "request.lua.tmp", "ack.txt", "response.txt"):
        (mailbox / stale).unlink(missing_ok=True)
    mock = harness.MockResolve(script, folder, clip, start, end, record)
    try:
        result = logged(folder, harness.run(
            [binary(), "resolve", "--model", "fake", "--format", "mov,png,matte",
             "-o", folder / "out"], env=env, timeout=harness.WORKER_TIMEOUT))  # fmt: skip
    finally:
        mock.close()
    print(result)
    print("mock Resolve:", json.dumps(mock.report(), indent=2))
    print(f"evidence: {folder}")
    return result.code


def type_text(window: int, text: str) -> None:
    """Posts the characters to the window, so the real keyboard is left alone."""
    import ctypes

    for char in text:
        ctypes.windll.user32.PostMessageW(window, 0x0102, ord(char), 0)  # WM_CHAR
        time.sleep(0.03)


def gui(args) -> int:
    if os.name != "nt":
        sys.exit("the GUI driver is Windows only")
    import uidrive

    folder = evidence("gui")
    env = harness.app_env()
    # The window runs from the evidence folder, so relative inputs are resolved here.
    files = [str(Path(f).resolve()) for f in args.input]
    with (folder / "app.log").open("wb") as log:
        proc = harness.popen([binary(), *(["open", *files] if files else [])], env=env, cwd=folder, stdin=subprocess.DEVNULL,
                             stdout=log, stderr=log)  # fmt: skip
    try:
        window = None
        deadline = time.monotonic() + 30
        while window is None and time.monotonic() < deadline and proc.poll() is None:
            window = next((w for w in uidrive.windows_of(proc.pid) if w[1]), None)
            time.sleep(0.2)
        if window is None:
            sys.exit(f"no window (exit {proc.poll()}), see {folder / 'app.log'}")
        print("window:", window[1])
        time.sleep(1.5)
        shots = 0
        for step in [*args.steps, "shot"]:
            kind, _, value = step.partition("=")
            if kind == "click":
                uidrive.click(window[0], *map(float, value.split(",")))
            elif kind == "type":
                type_text(window[0], value)
            elif kind == "sleep":
                time.sleep(float(value))
            elif kind == "shot":
                shots += 1
                uidrive.shot(window[0], str(folder / f"{shots:02d}.png"))
            else:
                sys.exit(f"unknown step {step!r}")
    finally:
        harness.kill_tree(proc)
    print(f"evidence: {folder}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = parser.add_subparsers(required=True)

    def command(name, func):
        p = sub.add_parser(name)
        p.set_defaults(func=func)
        return p

    command("doctor", doctor)
    p = command("app", app)
    p.add_argument("--real", action="store_true", help="real models and the real accelerator")
    p.add_argument("args", nargs="*")
    p = command("check", check)
    p.add_argument("source")
    p.add_argument("out_dir")
    p = command("mcp", mcp)
    p.add_argument("tool", nargs="?")
    p.add_argument("arguments", nargs="?", default="{}")
    p = command("resolve", resolve)
    p.add_argument("clip")
    p.add_argument("--source-range", type=int, nargs=2, metavar=("START", "END"))
    p.add_argument("--record-length", type=int, help="differs from the range: retimed, renders first")
    p = command("gui", gui)
    p.add_argument("--input", action="append", default=[], help="file to queue (repeatable)")
    p.add_argument("steps", nargs="*")
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

---
name: verify
description: Prove auto-nobg works by driving its real artifacts (the autonobg CLI, GUI and MCP server, the Python worker, and the Resolve Lua script against a mock Resolve) and checking the output files with ffprobe and pixel tests. Use after changing app/, core/, gui/, mcpsrv/, worker/, resolve/ or models.json, when asked to verify, test, run or screenshot the app, or before saying a change works.
---

# Verify auto-nobg

A proof is: the real command, its exit code and output, and a check of the files it wrote. A green `blood test` or `pytest` in `worker/` is not a proof.

All commands run from the repo root. `V` below stands for `uv run --project tests/e2e python .claude/skills/verify/scripts/verify.py`.

Needs `uv`, `ffmpeg`, `ffprobe`. The bridge needs `luajit`. The GUI driver needs Windows.

## Build

| Component | Command |
|---|---|
| App (CLI, GUI, MCP) | `blood build app.main -o dist/autonobg` |
| Worker | `uv sync --project worker --frozen --extra cpu` (or `--extra cu130` on NVIDIA) |
| Resolve script bundle | `blood run tools.bundle_lua.main` (rewrites `resolve/AutoNobg.bundled.lua`; `-- --check` only checks) |

Blood is pinned in `workspace.blood` (0.0.28). Setup: `scripts/setup-dev.ps1` or `scripts/setup-dev.sh`. On Windows `blood` is often not on `PATH`: `export PATH="$HOME/.blood/bin:$PATH:/c/Program Files/LLVM/bin"`.

The tools pick up `AUTONOBG_BIN`, else `dist/autonobg[.exe]`. When other agents are editing, copy `workspace.blood package.lock models.json app core gui mcpsrv tools site` to a scratch folder, build there, and point `AUTONOBG_BIN` at the result.

## Launch

There is no server to keep running. Build once, then each drive is one process.

| Mode | Command through the driver |
|---|---|
| CLI | `V app -- run clip.mp4 -o out --model fake --format mov,png,matte` |
| GUI | `V gui` |
| MCP | `V mcp` |
| Resolve mode | `V resolve clip.mp4` |

The driver redirects `LOCALAPPDATA` and `APPDATA` (Windows) or `HOME` and `XDG_DATA_HOME` (elsewhere) into `tests/e2e/.cache/data/home`, so it never touches the user's data dir, mailbox or Resolve scripts. It sets `AUTONOBG_ALLOW_FAKE=1`, `AUTONOBG_RESOURCE_DIR=<repo>` and `AUTONOBG_ACCEL=cpu`. The first worker start installs torch into that cache and takes minutes.

**Never run `install-watcher` for real, or `install-resolve-script` without `--no-watcher`.** They register a login item in the Windows registry or launchd, which redirecting the environment does not contain. Verify the watcher with `V app -- install-watcher --dry-run` and read the printed steps. `V app` refuses the unsafe forms. Do not run `uninstall-watcher` for real either: it removes the user's own watcher.

One run at a time per cache: they share one Resolve mailbox. For parallel runs set `AUTONOBG_E2E_CACHE` to a different folder for each.

## Doctor

`V doctor`. Read-only. It lists the tools, the binary and its build time, warns `STALE` when sources are newer than the binary, and shows which subcommands exist. Run it first when anything looks off. `V app -- doctor` asks the app itself and starts the worker.

## Drive and check

Make a fixture, run, check:

```bash
ffmpeg -y -f lavfi -i testsrc2=duration=1:size=320x240:rate=24 -pix_fmt yuv420p clip.mp4
V app -- run clip.mp4 -o out --model fake --format mov,png,matte
V check clip.mp4 out
```

The `fake` model makes pixels with luma above 128 opaque and the rest transparent, so `check` knows the right answer for every pixel. Raw ffprobe, when you want to read it yourself:

```bash
ffprobe -v error -select_streams v:0 -count_frames -show_entries stream=codec_name,profile,pix_fmt,nb_read_frames,r_frame_rate -of default=nw=1 out/clip_nobg.mov
```

ProRes 4444 is encoded from `yuva444p10le`. FFmpeg 8 reports `yuva444p12le` when decoding it. Both pass.

GUI steps run in order, with a final screenshot added: `V gui --input C:/abs/clip.mp4 shot click=0.9,0.95 sleep=5 shot`. `--input` files are queued with `autonobg open FILES`. `type=words` types into the focused field. Click positions are fractions of the window. Read the PNG to judge it; pick the next click from the screenshot. `tests/e2e/uidrive.py` also works on an already open window by exact title. Clicks are posted window messages, so the real mouse never moves.

## Tests

```bash
uv run --project tests/e2e pytest tests/e2e -m "not slow" -v
uv run --project tests/e2e pytest tests/e2e -m slow -v     # real FeyNobg, CUDA when present
```

Read the skip reasons (`-rs` is on). A skipped test proved nothing. The slow test skips unless the weights are cached or `AUTONOBG_E2E_DOWNLOAD=1` (885 MB).

## Evidence

`V app|mcp|resolve|gui` write to `tests/e2e/.cache/evidence/<time>-<command>/` and print the path. Report the command, exit code, the `check` or ffprobe lines, and for the GUI the screenshot you looked at. For output files outside that folder, name them.

## Cleanup

The driver kills the processes it started, including their children. Never kill `autonobg`, `python` or `Resolve` by name: the user may be running their own. Delete your scratch clips and `out/`. Keep `tests/e2e/.cache/evidence/`. Deleting `tests/e2e/.cache/data*` is safe and frees the worker venvs (the next run reinstalls them).

## What the mock does not prove

The Resolve checks run the installed Lua against a mock. Real Resolve's sandbox, timeline API, `Fusion.prefs` flush and the `--resolve-watcher` login path still need a manual run: see `scripts/resolve_live/README.md`.

## Feature map

[features/README.md](features/README.md) lists every feature, how to prove it, and what passes. Drive every entry point it lists for the feature you changed.

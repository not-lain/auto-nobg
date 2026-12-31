# Live Resolve test driver

Proves the auto-nobg round trip against a real DaVinci Resolve: a timeline clip goes out through the file mailbox (`docs/bridge.md`), `autonobg resolve` cuts it out, and the result lands on a track above the source at the same record frame.

Everything happens in a new project named `autonobg-live-test-<timestamp>`. Teardown deletes that project and no other. Nothing is installed into Resolve by these scripts.

| File | What it does |
|---|---|
| `make_media.py` | ffmpeg test clips: a moving bright box, 3 s, 1920x1080, 24 fps |
| `setup_project.py` | Project, timeline, clip A at the start, clip B at 50% speed (external API) |
| `run_flow.py` | Waits for Ping, runs `autonobg resolve` per clip, asserts, writes a JSON report |
| `teardown.py` | Deletes the test project (external API) |
| `live_in_app.lua` | Setup, verify and teardown from inside Resolve (free edition) |
| `bridge_ping.py` | Pings the mailbox or calls one handler, for debugging |

Media, state and reports live in `%LOCALAPPDATA%\com.autonobg\resolve-live-test`.

## External scripting on this machine: not confirmed

Checked on 2026-12-31 with Resolve closed.

- `Resolve.exe` is 21.1.1.10. Registry and uninstall entry say `DaVinci Resolve`, and the log says `Running DaVinci Resolve v21.1.1.0010`. None says `Studio`. This suggests the free edition, but it is not proof.
- `%APPDATA%\...\Preferences\config.dat` has `System.Scripting.Mode = 1`.
- `fusionscript.dll` loads in Python 3.14 and in `ResolvePython.exe`. `scriptapp("Resolve")` returns `None` in both, and `Resolve()` is `nil` in `fuscript.exe`. With Resolve closed, that is expected on either edition, so it decides nothing.
- Blackmagic's `Developer\Scripting\README.md` documents the "External scripting" preference under "In DaVinci Resolve Studio".
- The third-party [davinci-resolve-mcp README](https://github.com/samuelgursky/davinci-resolve-mcp/blob/main/README.md) reports that the free edition refuses external processes, and that 21.1 also moved Python scripting to Studio.

To decide it: open Resolve, then run `python -c "import sys; sys.path.insert(0, r'scripts\resolve_live'); import common; print(common.connect().GetProductName())"`. `DaVinci Resolve Studio` means use path A. A "returned None" error means use path B.

## Prerequisites

- Python 3.10+, `ffmpeg` on PATH, `uv` (the app starts its worker with it).
- An app binary: `AUTONOBG_BIN`, else `dist\autonobg.exe`, else `C:\tmp\autonobg.exe`. Build with `blood build app.main -o dist/autonobg`.
- The bridge script in Resolve. You install it yourself with `autonobg install-resolve-script` (this writes into your Resolve Scripts folder), then restart Resolve.
- **Stop `autonobg --resolve-watcher` during the test.** The bridge script asks the app to open. A running watcher starts `autonobg --resolve`, which opens the app window on the same mailbox. Closing that window sends `Exit`, stopping the bridge.
- Save your work. Then create or open an untitled project.

`run_flow.py` sets `AUTONOBG_ALLOW_FAKE=1`, sets `AUTONOBG_RESOURCE_DIR` to this repo when unset, and runs `autonobg resolve --model fake --format mov,matte -o <dir>`.

## Path A: Studio (external scripting)

1. In Resolve: Preferences > System > General > External scripting using: Local. Restart if you changed it.
2. `python scripts/resolve_live/setup_project.py`. It refuses to leave a named project unless you save it and pass `--switch-project`.
3. In Resolve: Workspace > Scripts > AutoNobg.
4. `python scripts/resolve_live/run_flow.py`
5. `python scripts/resolve_live/teardown.py` (`--keep-files` keeps media and reports).

## Path B: free edition

The sandboxed Lua state has no `require` or `io`, so `live_in_app.lua` is self-contained. Start it from Workspace > Console with the **Lua** tab selected. Replace `<repo>` with the checkout path. Keep the media folder path ASCII.

1. `python scripts/resolve_live/make_media.py`
2. Console: `fu:SetData("AutoNobgLive", "setup"); fu:RunScript([[<repo>\scripts\resolve_live\live_in_app.lua]])`
3. Workspace > Scripts > AutoNobg.
4. `python scripts/resolve_live/run_flow.py --no-api`. For each clip it asks you to put the playhead over it, then press Enter.
5. Console, same line as step 2 with `"verify"`. It checks the media pool and the matte items, which the mailbox cannot show, and writes `report_in_app.json`.
6. Console, same line with `"teardown"`.

If `fu:RunScript` does nothing from the Console, copy `live_in_app.lua` into `%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility` yourself and run it from Workspace > Scripts (it runs `setup` unless `AutoNobgLive` says otherwise).

## What is asserted

For each source clip: `autonobg resolve` exits 0; exactly one new `_nobg` item sits above the source with the same record start and end; the `auto-nobg matte` track exists and is disabled; the `auto-nobg` bin holds `<clip>_nobg.mov`; a matte item starts with the source. The last two need path A, or `verify` in path B. `run_flow.py` exits 0 only when nothing failed, and prints how many checks it skipped.

## Caveats

- None of this has run against a live Resolve yet. It was exercised against fakes (see below).
- Clip B is retimed, so the app renders it through the Deliver page first.
- `TimelineItem.SetSpeed` exists from 21.1. If it fails, setup places a 6 s ffmpeg-slowed file as clip B and says so in `clip_b_retime`. The render path is then not covered.
- `bridge_ping.py` and the app share one `request.lua`. Do not ping while a run is in progress.
- Rerunning `run_flow.py` without teardown stacks more results on new tracks. Assertions only count items that are new in that run.

## Tested so far

- `bridge_ping.py` against the repo's real `bootstrap.lua` and `core.lua` under luajit with a fake `fu`: Ping, an unknown handler, a multi-piece request body, and no listener.
- Setup, run_flow and teardown against a fake Python Resolve object, and `live_in_app.lua` against a fake Lua one, with real ffmpeg media. The harnesses were throwaway and are not committed.

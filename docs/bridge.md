# Resolve bridge

This is the contract between the Blood app (`core/bridge.blood`, `core/launcher.blood`) and the Lua script that runs inside DaVinci Resolve (`resolve/modules/*.lua`). It is a port of the AutoSubs design. Read `../auto-subs/Resolve-Integration/README.md` for why it works this way. The short version: Resolve 21.1's free edition sandboxes Lua, so there are no sockets, `io`, `os.execute`, `require`, `loadfile` or `dofile`.

Reference implementation: `../auto-subs/AutoSubs-App/src-tauri/src/resolve_bridge.rs`, `resolve_launcher.rs`, `resources/modules/bootstrap.lua`, `resources/modules/autosubs_core.lua`.

## Mailbox

The mailbox directory is `<data_local>/com.autonobg/resolve-bridge`:

| OS | `<data_local>` |
|---|---|
| Windows | `%LOCALAPPDATA%` |
| macOS | `~/Library/Application Support` |
| Linux | `$XDG_DATA_HOME`, else `~/.local/share` |

The installer (`core/install.blood`) bakes the absolute path into the installed Lua script and creates the folder. Resolve's Lua file API does not take UTF-8 paths, so when the Windows path is not ASCII the app picks another folder (`core.bridge.mailbox`):

1. The 8.3 short form of `%LOCALAPPDATA%`, when Windows has one and it is ASCII: `C:/Users/ZO~1/AppData/Local/com.autonobg/resolve-bridge`. It stays inside the user's profile, with the profile's access list.
2. Otherwise `%PROGRAMDATA%/com.autonobg/<hash of the user name>/resolve-bridge`, so each user has a folder of their own.

The window still calls `core.bridge.mailbox_dir`, which skips step 1. It moves to `core.bridge.mailbox` with the rest of the window's migration.

The app holds a lock file (`.bridge.lock`) in the mailbox for each whole call, so the window, the command line and the MCP server never overwrite each other's request or reply. A call that cannot get the lock within its own timeout fails.

### App to Resolve

The app writes `request.lua.tmp`, then renames it to `request.lua`. The file is written as Lua, but the script reads it as data:

```lua
return { id = "1767182400000001", body = table.concat({
[==[{"func":"GetTimelineInfo"]==],
[==[,"x":1}]==],
}) }
```

- A body that fits in one piece has no `table.concat`: `return { id = "…", body = [==[…]==] }`.
- `id` is 1 to 40 digits. It starts with the 13 digits of the app's unix time in milliseconds, and is unique and increasing.
- `body` is JSON, split into pieces of at most 60000 bytes on UTF-8 boundaries, because `ReadLine` cuts lines at 65535 bytes.
- The long-bracket level (`[==[`) is at least 1, the same for every piece, and chosen so that no piece contains `]==]`. A piece must not end in `]` followed by exactly `level` `=` characters.

### Resolve to app

- Lua polls for `request.lua` every 50 ms. It reads the file with `fu:OpenFile(path, 1)` and `ReadLine`.
- It never runs the file. It parses it and accepts only the two shapes above, with optional line breaks between tokens. Anything else is logged, deleted and not answered.
- It deletes and does not answer requests older than 120 s, using the `id` timestamp.
- It writes `ack.txt` as `<id>:` right away. Then it deletes `request.lua` (the claim), runs the handler, and writes `response.txt` as `<id>:<base64(json)>`.
- Writes go through `fu:OpenFile(path, 2)` and `WriteLine`. Never use `file:Write`, which writes nothing.
- Bytes `>= 0x80` in the response JSON go through base64, so no extra escaping is needed. Names and paths from Resolve's API may be in the ANSI code page, so the app reads bytes that are not UTF-8 as Windows-1252.
- Lua claims a request by removing it with `os.remove`. If the sandbox lacks `os.remove`, it empties the file instead.
- The app polls for ack and response every 50 ms. Missing the ack after 2 s means the bridge is not running. The overall timeout defaults to 180 s, and is longer for `RenderClips` (30 min).

### Errors

A handler failure responds `{"error": true, "message": "...", "func": "<func>"}`. An unknown `func` responds with `message: "unknown function"`.

## Handlers

All frame numbers are integers. "Timeline frames" are record frames in the timeline's own frame rate.

### `Ping`

Request `{}`. Response `{"ok": true, "version": "0.1.0", "resolve": "21.1.2", "product": "DaVinci Resolve"}`.

### `GetTimelineInfo`

Request `{}`. Response:

```json
{"project": "Demo", "timeline": "Edit 1", "timeline_id": "…", "fps": "23.976", "start_frame": 86400, "end_frame": 87600,
 "tracks": [{"index": 1, "name": "Video 1", "enabled": true, "locked": false}],
 "items": [{"item_id": "…", "name": "clip.mp4", "track": 1, "start": 86400, "end": 86640, "selected": true}]}
```

`items` lists the video items on enabled tracks between the In/Out marks, or on the whole timeline when no marks are set. `selected` is true for `GetCurrentVideoItem()`.

`autonobg resolve --all` and the window's clip list leave out the app's own results: items on tracks whose name starts with `auto-nobg`, and items named `*_nobg` or `*_matte`, with or without an extension or a frame range. This is the app's rule, so `items` still lists them.

### `GetClipSources`

Request `{"item_ids": ["…"]}`. Response `{"clips": [ClipSource]}`, where:

```json
{"item_id": "…", "name": "clip.mp4", "file_path": "C:/media/clip.mp4", "track": 1,
 "record_start": 86400, "record_end": 86640,
 "source_start": 120, "source_end": 360, "source_fps": "23.976",
 "needs_render": false, "reason": null}
```

- `source_start` and `source_end` come from `GetSourceStartFrame()`/`GetSourceEndFrame()`. Before Resolve 18.5, they fall back to `GetLeftOffset()` plus duration. The range is half-open in source frames.
- `needs_render` is true, with `reason`, for items with no `File Path`, compound or Fusion clips, generators, and retimed clips (speed not equal to 100%, detected when source length, converted to the timeline frame rate, differs from record length by more than a frame). Image sequences and items with a Fusion composition also need a render. `GetSourceEndFrame()` is not documented as inclusive or exclusive, so the script takes the reading that matches the record length and always reports a half-open range.

### `RenderClips`

Request `{"item_ids": ["…"], "dir": "C:/…/renders"}`. Renders each item's record range to ProRes 422 HQ `.mov` in `dir`. It renders one job at a time with only that item's video track enabled, so clips on other tracks stay out of the cutout. It saves the user's render settings, current page, marks and video track states, and restores them when the batch ends, is cancelled, or the bridge stops. Response:

```json
{"renders": [{"item_id": "…", "path": "C:/…/renders/<item_id>.mov", "ok": true, "error": null}]}
```

The handler returns once the jobs have started, with `{"started": true, "job_ids": [...]}`. The app then polls `GetRenderProgress` until `done`, and reads `renders` from the final progress response.

### `GetRenderProgress`

Request `{}`. Response `{"active": true, "progress": 42, "status": "Rendering", "done": false, "renders": [...]}`. `progress` covers the whole batch. `status` is `Idle`, `Rendering`, `Completed`, `Failed` or `Cancelled`. The script judges a job by `Error` and `CompletionPercentage`, never by Resolve's localized status text. The batch advances even when the app does not poll.

### `CancelRender`

Request `{}`. Response `{"cancelled": true}`.

### `ImportResults`

Request:

```json
{"results": [{"item_id": "…", "kind": "prores4444", "path": "C:/out/clip_nobg.mov"},
             {"item_id": "…", "kind": "png_seq", "path": "C:/out/clip_nobg_%06d.png", "start_index": 0, "end_index": 239},
             {"item_id": "…", "kind": "matte", "path": "C:/out/clip_matte.mov"}],
 "bin": "auto-nobg", "placement": "track_above"}
```

For each result:

1. Import it into the media pool bin `bin`, creating the bin if needed. A PNG sequence uses `ImportMedia({{FilePath = path, StartIndex = s, EndIndex = e}})`.
2. Take the first video track above the source item's track whose record range is empty. If none exists, `AddTrack("video")`. Locked tracks are skipped. A track added for a cutout is named `auto-nobg cutout`, and one added for a matte `auto-nobg matte`. Existing tracks keep their names. Mattes only go on tracks named `auto-nobg matte`, and cutouts never go on those or on disabled tracks. Cutouts are placed before mattes.
3. Call `AppendToTimeline({{mediaPoolItem = mpi, startFrame = 0, endFrame = n - 1, recordFrame = record_start, trackIndex = t, mediaType = 1}})` with integer frames. `n` is the record length in the imported media's frames. If the clip lands one frame short, the script retries with `endFrame = n`.
4. Verify the returned item (a blocked append returns a dead item), and that its `GetStart()` equals `record_start`. Disable the matte track.

Response: `{"placed": [{"item_id": "…", "kind": "prores4444", "track": 2, "ok": true, "error": null}]}`, in request order. A failed result has `track: null` and does not stop the others.

### `Exit`

Request `{}`. Response `{"ok": true}`. A running render is cancelled, then the script stops.

## Launching the app from Resolve

The script can't start programs. To open the app:

1. When the user runs Workspace > Scripts > AutoNobg, the script sets `Global.AutoNobgBridge.LaunchRequest = "<unix_seconds> <nonce>"`. It flushes with `fu:SavePrefs()`, or with `fu:SetData("AutoNobgBridge.Flush", t)` where `SavePrefs` is missing.
2. A watcher process, `autonobg --resolve-watcher`, starts at login. It reads the newest `Fusion.prefs` under `<resolve_support>/Fusion/Profiles/*/Fusion.prefs` once a second. When it sees a request that is new and under 30 s old, it launches `autonobg --resolve`. That opens the window on the timeline: it lists the selected clip, or every source clip when none is selected, processes them on Start, imports the results, and sends `Exit` when the window closes. To process without a window, run `autonobg resolve`.
3. The script then runs its mailbox loop until the app sends `{"func": "Exit"}`, or a newer launch takes over (the `Probe`, `ProbeAck`, `Owner` and `Stop` keys under `Global.AutoNobgBridge`).

| OS | Resolve support dir |
|---|---|
| Windows | `%APPDATA%/Blackmagic Design/DaVinci Resolve/Support` |
| macOS | `~/Library/Application Support/Blackmagic Design/DaVinci Resolve` |
| Linux | `~/.local/share/DaVinciResolve` |

## Install paths for the script

| OS | Path |
|---|---|
| Windows | `%APPDATA%/Blackmagic Design/DaVinci Resolve/Support/Fusion/Scripts/Utility/AutoNobg.lua` |
| macOS | `~/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility/AutoNobg.lua` |
| Linux | `~/.local/share/DaVinciResolve/Fusion/Scripts/Utility/AutoNobg.lua` (do not also write `/opt/resolve/…`, or the menu shows it twice) |

## Sandbox rules

- Never touch `fu.UIManager`, not even to test whether it exists. In the free edition that opens an upgrade dialog.
- Never run a long loop from `fusion:Execute` or a `.scriptlib`.
- Keep `fusion:` calls in the idle loop to a minimum.
- The Deliver page must be open to render. Retry `StartRendering` once when it returns false.
- Check syntax with `luajit -bl <file> /dev/null`.

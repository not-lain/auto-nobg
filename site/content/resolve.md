# DaVinci Resolve

## Set up

```sh
autonobg install-resolve-script
```

This command does two things:

- It writes `AutoNobg.lua` into Resolve's `Fusion/Scripts/Utility` folder.
- It registers a watcher to start at login. The watcher opens the app when the script asks.

On Windows and Linux, the watcher starts at your next login. To use it before then, run `autonobg --resolve-watcher` and leave it running.

## Cut out clips

1. Open a timeline in Resolve.
2. Put the playhead over a clip.
3. Choose **Workspace > Scripts > AutoNobg**. The app opens.
4. Pick a model and outputs.
5. Press **Start**.

The app lists the clip under the playhead. If there is none, it lists every clip on the timeline, or between the In and Out marks.

To work without the window, keep the script running and use [`autonobg resolve`](cli.md#resolve), with `--all` or `--items` for several clips. An agent can use the [MCP tools](mcp.md).

## What you get back

- The results go into a media pool bin named `auto-nobg`.
- Each result lands at the source clip's record position, on the first free track above it. A track is added when none is free.
- Mattes go on their own track, which is disabled.

## Why there is a mailbox and a watcher

The free edition of Resolve blocks external scripting, so no outside program can call into it. auto-nobg runs a script inside Resolve instead. That script is sandboxed: it cannot open sockets or start programs.

- **A file mailbox** carries messages. The app writes a request file, and the script writes the response.
- **The watcher** opens the app, because the script cannot. The script leaves a request in Resolve's preferences, and the watcher sees it.
- **A render step** covers clips whose file cannot be read directly, such as retimed, compound, and Fusion clips. The script renders them to ProRes 422 HQ on the Deliver page, then restores your render settings, page, and marks.

The [Resolve bridge](bridge.md) page has the full contract.

## Watcher registration

| Platform | Where `install-watcher` registers it |
|---|---|
| Windows | The `AutoNobgWatcher` value under `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` |
| macOS | The LaunchAgent `com.autonobg.watcher` |
| Linux | `~/.config/autostart/autonobg-watcher.desktop` |

To see the steps without running them, use `autonobg install-watcher --dry-run`. To remove the registration, use `autonobg uninstall-watcher`.

## Troubleshooting

| Symptom | What to check |
|---|---|
| `AutoNobg` is missing from Workspace > Scripts | Run `autonobg install-resolve-script`, then restart Resolve |
| The script runs but the app does not open | Start `autonobg --resolve-watcher`. A request older than 30 seconds is ignored |
| The app says Resolve is not answering | Run **Workspace > Scripts > AutoNobg** again, then press **Reload timeline** |
| A clip is rendered before processing | Expected for retimed, compound, Fusion, generator, and image sequence clips |
| A result is not placed on the timeline | Check that the track above is not locked. The file is still on disk and in the media pool |

The script prints its messages, prefixed with `[AutoNobg]`, to **Workspace > Console**.

On Windows, if your user name has non-ASCII characters, the mailbox moves to `%PROGRAMDATA%\com.autonobg\resolve-bridge`. Keep media and output paths in plain ASCII if imports fail.

# Resolve mode

## Sub-features
`install-resolve-script --no-watcher`, `install-watcher --dry-run`, mailbox round trip, source-range processing, render fallback for retimed clips, import and placement.

## How to get to it (user POV)
In Resolve: Workspace > Scripts > AutoNobg opens the app. Or run `autonobg resolve` while the script is running.

## Driving it with verify.py
`V resolve clip.mp4 --source-range 6 18` for a trimmed clip. Add `--record-length 8` to make it retimed, which renders first. The printed report shows each import, append and render.

## Gotchas
- The mock has one clip named `shot.mp4`, so outputs are `shot_*`.
- `V check` compares whole files. `test_bridge.py` does the source-range comparison.
- The mock accepts what real Resolve might not. A change to `resolve/modules` also needs `luajit resolve/tests/mock_resolve_test.lua`, a rebuilt bundle and a manual Resolve run.
- `--resolve-watcher` and the menu launch are not covered.

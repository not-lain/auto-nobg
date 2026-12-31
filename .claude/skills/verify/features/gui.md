# GUI

## Sub-features
Queue files, choose model, prompt, formats and output folder, run, cancel, progress, the Hub panel (search, compat chips, "Show all", add), Resolve mode.

## How to get to it (user POV)
Start `autonobg` with no arguments or `autonobg open FILES`. From Resolve, Workspace > Scripts > AutoNobg opens `autonobg --resolve`. "Browse Hub" opens the Hub panel.

## Driving it with verify.py
`V gui --input C:/abs/clip.mp4 shot` then add `click=fx,fy type=text sleep=N shot` steps from what the screenshot shows. There are no accessibility handles, so clicks are by position.

## Gotchas
- Windows only. Screenshots use PrintWindow; a plain screen grab shows the desktop instead of the GPU-drawn window.
- A Hub search starts the worker, so allow some seconds before the screenshot.
- The fake model is selectable only if the GUI lists hidden models under `AUTONOBG_ALLOW_FAKE=1`. Check the screenshot before pressing run, or you start a real download.
- The window takes focus and clicks move the real mouse.

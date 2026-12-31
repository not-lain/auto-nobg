# CLI

## Sub-features
`run` (mov, png, matte, and combined), image input, several inputs, `models list|pull`, `doctor`, exit codes.

## How to get to it (user POV)
`autonobg run <inputs> -o DIR [--model --format --prompt --device --batch --refine --smooth]` in a terminal.

## Driving it with verify.py
`V app -- run clip.mp4 -o out --model fake --format mov,png,matte`, then `V check clip.mp4 out`. For the real model: `V app --real -- run photo.png -o out --format png`, then look at the PNG.

## Gotchas
- No arguments opens the GUI. Use `--help` for the help text.
- A video's PNGs go to `<stem>_nobg_png/<stem>_nobg_%06d.png` from 0. An image gives `<stem>_nobg.png`.
- Try paths with spaces, non-ASCII and `%`: ffmpeg reads `%` in an image output path as a pattern.

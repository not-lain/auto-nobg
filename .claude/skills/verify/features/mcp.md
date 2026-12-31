# MCP server

## Sub-features
`list_models`, `pull_model`, `remove_background`, `probe_media`, `resolve_timeline`, `resolve_process_selection`, `doctor`, progress notifications.

## How to get to it (user POV)
An agent runs `autonobg mcp` and speaks newline-delimited JSON-RPC on stdio.

## Driving it with verify.py
`V mcp` lists tools. `V mcp remove_background '{"inputs":["C:/abs/clip.mp4"],"out_dir":"C:/abs/out","model_id":"fake","formats":["prores4444","png_seq","matte"]}'`, then `V check`.

## Gotchas
- `formats` uses `prores4444`, `png_seq`, `matte`, not the CLI's `mov,png`.
- Use absolute paths: relative ones resolve against the server's working directory.
- `python -m` style logging on stdout breaks the protocol; the client fails on any non-JSON line.

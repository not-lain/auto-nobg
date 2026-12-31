# Feature map

| Feature | How to prove it | Passes when |
|---|---|---|
| [CLI run, video](cli-run.md) | `pytest tests/e2e/test_cli.py` | exit 0, stdout is one JSON document, progress on stderr, frame count equals input, mov is ProRes 4444 with alpha, PNGs are RGBA, matte is gray, alpha follows the fake rule |
| [CLI run, image](cli-run.md) | `test_cli.py::test_image_in_png_out` | one PNG in, only `<stem>_nobg.png` out, RGBA |
| [CLI errors, models, doctor](cli-run.md) | `test_cli.py -k "usage or missing or models or doctor"` | bad usage exits 2 and writes nothing, missing input exits 1, `models list` hides `fake` without the env var, doctor lists a `cpu` device |
| [MCP server](mcp.md) | `pytest tests/e2e/test_mcp.py` | tools listed, `remove_background` returns `structuredContent` paths that exist and pass the pixel checks, missing input is `isError`, exits 0 on EOF |
| [Resolve mode](resolve.md) | `pytest tests/e2e/test_bridge.py` | every placed item `ok`, outputs cover exactly the source range, imports land in bin `auto-nobg`, appends at the item's record frame above its track, retimed clips render first |
| [GUI](gui.md) | `pytest tests/e2e/test_gui.py`, then `V gui` | a window titled `auto-nobg` opens, screenshot is not blank, queued files finish and their outputs pass `V check` |
| [Real model](cli-run.md) | `pytest tests/e2e -m slow` | ball on grey: center alpha above 230, corner below 25, on CUDA when present |

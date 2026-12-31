# MCP server

`autonobg mcp` runs a [Model Context Protocol](https://modelcontextprotocol.io/) server over stdio, so an AI agent can remove backgrounds for you. The media stays on your machine. What your agent sends to its own model provider, such as file paths and tool results, depends on the agent.

## Connect a client

For Claude Code:

```sh
claude mcp add autonobg -- autonobg mcp
```

Most other clients take an `mcpServers` block:

```json
{
  "mcpServers": {
    "autonobg": {
      "command": "autonobg",
      "args": ["mcp"],
      "env": {
        "AUTONOBG_RESOURCE_DIR": "/path/to/auto-nobg"
      }
    }
  }
}
```

Use the full path to the binary if `autonobg` is not on the client's `PATH`. For a source build, set `AUTONOBG_RESOURCE_DIR` to your checkout, because clients often start servers from another folder. Add `HF_TOKEN` to `env` for gated models.

## Tools

A `?` marks an optional argument.

| Tool | Arguments | What it does |
|---|---|---|
| `list_models` | none | List built-in and added models, and whether each is downloaded |
| `search_models` | `query?`, `limit?`, `include_unknown?` | Search the Hub. `include_unknown` searches the whole Hub and lists incompatible repos too |
| `inspect_model` | `repo` | Read a Hub repo's size, license, and compatibility |
| `add_model` | `repo`, `force?` | Add a Hub repo to your models. Downloads nothing. `force` adds an `unknown` repo |
| `pull_model` | `model_id` | Download a model's weights |
| `probe_media` | `path` | Read size, frame rate, frame count, and audio of a file |
| `remove_background` | See below | Process files, folders, or globs |
| `resolve_timeline` | none | Read the timeline open in Resolve |
| `resolve_process_selection` | See below | Process Resolve clips and place the results |
| `doctor` | none | Check `ffmpeg`, `ffprobe`, `uv`, the accelerator, and the worker |

The first tool that starts the Python worker can take minutes, while PyTorch installs.

### `remove_background` arguments

| Argument | Type | Meaning |
|---|---|---|
| `inputs` | list of strings, required | Files, folders, or globs. Absolute paths are safest |
| `out_dir` | string, required | Output folder, created if missing |
| `model_id` | string | An id from `list_models`, or `hf:owner/name` |
| `prompt` | string | What to keep, for text-prompted models |
| `formats` | list of `prores4444`, `png_seq`, `matte` | Default `["prores4444"]`. Use `png_seq` for images |
| `device` | `auto`, `cuda`, `mps`, `cpu` | Where the model runs |
| `batch_size` | integer, 1 or more | Frames per model call |
| `refine_foreground` | boolean | Estimate the foreground color under soft edges |
| `temporal_smooth` | number from 0 up to, not including, 1 | Matte smoothing across frames |
| `recursive` | boolean | Also take folders inside the input folders |
| `skip_existing` | boolean | Skip inputs whose outputs are all there and complete |

The result lists `results`, `skipped`, and `failed`. Existing `_nobg` files are overwritten unless `skip_existing` is true.

### `resolve_process_selection` arguments

| Argument | Type | Meaning |
|---|---|---|
| `item_ids` | list of strings | Item ids from `resolve_timeline`. Omit for the clip under the playhead |
| `formats` | list | Same values as above |
| `model_id` | string | The model |
| `prompt` | string | What to keep |
| `out_dir` | string | Default is a new folder in the data folder |

This tool changes the open Resolve project. Both `resolve_*` tools need the [AutoNobg script](resolve.md) running.

## Resources and prompts

| Kind | Name | Content |
|---|---|---|
| Resource | `autonobg://models.json` | The model registry |
| Resource | `autonobg://docs/protocol.md` | The worker protocol |
| Prompt | `cut_out_subject` | Arguments `path` and `subject`. Cuts the subject out with SAM3 |

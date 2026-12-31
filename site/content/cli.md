# CLI reference

```text
autonobg                              open the window
autonobg open [inputs]...             open the window with inputs queued
autonobg run <inputs>... -o <dir>     process files
autonobg models <command>             search, add, list, or download models
autonobg doctor                       check tools and devices
autonobg resolve                      process clips on the Resolve timeline
autonobg install-resolve-script       add AutoNobg to Resolve's Scripts menu
autonobg install-watcher              start the Resolve watcher at login
autonobg uninstall-watcher            stop starting it at login
autonobg mcp                          serve MCP tools over stdio
```

`autonobg --help` and `autonobg <command> --help` show the flags of the build you have. `autonobg --version` prints the version.

Results go to stdout as JSON, except for the `models search` table and the `--dry-run` steps. Progress and errors go to stderr.

| Exit code | Meaning |
|---|---|
| 0 | Success |
| 1 | Something failed while it ran |
| 2 | The command line was wrong |

## run

```sh
autonobg run a.mp4 stills/ "shots/*.mov" -o out --format mov,matte
```

Inputs are videos, images, folders, or globs. `-o` is required.

| Flag | Value | Default | Meaning |
|---|---|---|---|
| `-o`, `--out` | folder | | Output folder |
| `--model` | id or `hf:owner/name` | `feynobg` | The [model](models.md) |
| `--prompt` | text | | What to keep, for models that take text |
| `--format` | `mov`, `png`, `matte`, comma separated | `mov` | Outputs to write |
| `--device` | `auto`, `cuda`, `mps`, `cpu` | `auto` | Where the model runs |
| `--batch` | number | 1 | Frames per model call |
| `--no-half` | | | Do not use fp16 on CUDA |
| `--refine` | | | Estimate the foreground color under soft edges |
| `--smooth` | from 0 up to, not including, 1 | 0 | Temporal smoothing of the matte |
| `--recursive` | | | Also take folders inside the input folders |
| `--skip-existing` | | | Skip inputs whose requested outputs are all there and complete |
| `--fail-fast` | | | Stop at the first input that fails |
| `--report` | file | | Write a JSON summary of the run to this file |

The `mov` output keeps the source audio as 16-bit PCM. The PNG sequence and the matte have no audio.

### Batches

- A folder contributes its video and image files. Hidden files are skipped.
- Quote a glob so that auto-nobg expands it. `*`, `?`, `[...]`, and `**` work.
- One worker processes all inputs, so the model loads once.
- A failed input does not stop the others, unless you pass `--fail-fast`.
- Two inputs with the same name do not collide: the second `clip` becomes `clip_2`.
- Existing outputs are overwritten, unless you pass `--skip-existing`.
- The run is refused if an output would overwrite an input.

The last line on stdout has `results`, `skipped`, and `failed`. The `--report` file has one entry for every input, with a `status` of `done`, `skipped`, `failed`, `cancelled`, or `not_run`, and the error text for a failure.

## open

```sh
autonobg open clip.mp4 shots/
```

Opens the [desktop app](app.md) with the inputs queued. It does not start the run.

## models

| Command | What it does |
|---|---|
| `models list` | List the built-in models and the models you added |
| `models search [query]` | Search the Hugging Face Hub. With no query, list the most downloaded compatible models |
| `models info <id>` | Show one model, or a Hub repo you have not added |
| `models add <owner/name>` | Add a Hub repo to your models |
| `models remove <id>` | Remove a model you added |
| `models pull <id>` | Download a model's weights |

`models search` takes `--limit` (1 to 50, default 20), `--all` to search the whole Hub and list incompatible repos too, and `--json`. `models add` takes `--pull` to download the weights too, and `--force` to add a repo whose compatibility could not be checked. See [Models](models.md).

## doctor

Prints the data folder, the resource folder, the Resolve mailbox folder, the paths of `ffmpeg`, `ffprobe`, and `uv`, the accelerator, and the worker's versions. It exits 1 when something is missing.

## resolve

Processes clips on the open Resolve timeline without a window. The [AutoNobg script](resolve.md) must be running in Resolve.

```sh
autonobg resolve --all --format mov,matte
```

| Flag | Meaning |
|---|---|
| none | The clip under the playhead |
| `--items <ids>` | A comma list of timeline item ids |
| `--all` | Every video item on the timeline (between the In and Out marks, if set) |

It also takes `-o`, `--model`, `--prompt`, `--format`, `--device`, `--batch`, `--no-half`, `--refine`, and `--smooth`, as `run` does. Without `-o`, each run writes to a new folder in the data folder. `--items` and `--all` cannot be combined.

## install-resolve-script

Writes `AutoNobg.lua` into Resolve's Scripts menu and registers the watcher to start at login. `--no-watcher` skips the watcher. Run the command again after you update auto-nobg.

## install-watcher and uninstall-watcher

`install-watcher` registers `autonobg --resolve-watcher` to start at login. `uninstall-watcher` removes the registration. Both take `--dry-run`, which prints what would change and changes nothing.

## mcp

Serves the [MCP tools](mcp.md) on stdin and stdout.

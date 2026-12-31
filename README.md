# auto-nobg

Local AI background removal for video and images. No cloud, no subscription, and your footage never leaves your machine.

Use it as a desktop app, from the command line, inside **DaVinci Resolve**, or from an AI agent. It is the background-removal sibling of [AutoSubs](https://github.com/tmoroney/auto-subs).

![The auto-nobg window processing two clips](site/static/img/app-progress.png)

- **Three outputs:** a ProRes 4444 cutout with alpha and the source audio (`clip_nobg.mov`), an RGBA PNG sequence (`clip_nobg_png/`), and a grayscale matte (`clip_matte.mov`).
- **Models:** FeyNobg by default, SAM3 when you want to name what to keep, and compatible models from the Hugging Face Hub.
- **Batches:** files, folders, and globs, with skip, fail-fast, and a JSON report.
- **Runs locally:** NVIDIA CUDA, Apple MPS, or the CPU (slowly).

**[Docs](https://not-lain.github.io/auto-nobg/)**

> [!NOTE]
> auto-nobg is early software built on [Blood](https://github.com/anomalyco/blood), a pre-release language. Release builds are unsigned.

---

## Platform support

| Platform | Status | Acceleration |
|---|---|---|
| Windows x64 | Works and was tested on real hardware. Blood marks its Windows support as **experimental** | CUDA, else CPU |
| Linux x64 | Has a CI build. **Not verified on hardware yet** | CUDA, else CPU |
| Linux arm64 | Has a release build job. **Not verified on hardware yet** | CUDA, else CPU |
| macOS Apple Silicon (15+) | Has a CI build. **Not verified on hardware yet** | MPS |
| macOS Intel | **Not supported** | None |

Intel Macs cannot run auto-nobg. The model library depends on `transformers` 5, which needs PyTorch 2.4 or newer, and the last PyTorch release for Intel Macs is 2.2.2.

## Requirements

- [uv](https://docs.astral.sh/uv/), which installs Python and the worker's packages.
- `ffmpeg` and `ffprobe` on `PATH`, or next to the `autonobg` binary.
- To build: Blood 0.0.28 (exactly this version) and Clang 16+ (19+ on Linux). Windows also needs `lld-link` and the MSVC C++ Build Tools.
- The desktop window on Linux also needs [wgpu-native](https://github.com/gfx-rs/wgpu-native) v29 and a Vulkan driver.

## Install

Download the archive for your platform from the [latest release](https://github.com/not-lain/auto-nobg/releases/latest), unpack it, and run `bin/autonobg doctor`. Check the archive against `SHA256SUMS.txt` from the same release. The Linux archives are command line only.

To build from source instead:

```bash
git clone https://github.com/not-lain/auto-nobg
cd auto-nobg
./scripts/setup-dev.sh          # Windows: .\scripts\setup-dev.ps1
```

Then build with the `PATH` the script prints:

```bash
blood build app.main --release -o dist/autonobg
./dist/autonobg doctor
```

The first run installs PyTorch into the data folder. The CUDA build is several gigabytes. The first use of a model downloads its weights (FeyNobg is about 885 MB).

On a laptop with an RTX 5080, FeyNobg processed 1080p video at about 4 frames per second. Treat that as a rough figure from one machine.

---

## Quick start

### Desktop app

Run `autonobg`, add files or a folder, pick a model and the outputs, and press **Start**. `autonobg open clip.mp4 shots/` opens it with inputs queued.

### Command line

```bash
autonobg run clip.mp4 -o out --format mov,matte
autonobg run shots/ "takes/*.mov" -o out --recursive --skip-existing --report out/report.json
HF_TOKEN=hf_... autonobg run clip.mp4 -o out --model sam3 --prompt "the dog"
```

### DaVinci Resolve

1. Run `autonobg install-resolve-script` once. It also registers a watcher to start at login (`--no-watcher` skips that). On Windows and Linux the watcher starts at your next login, or run `autonobg --resolve-watcher` now.
2. In Resolve, put the playhead over a clip and choose **Workspace > Scripts > AutoNobg**.
3. Press **Start** in the app. The results land on a track above the source, and in a media pool bin named `auto-nobg`.

The free edition of Resolve blocks external scripting, so the app and the script talk through [a file mailbox](docs/bridge.md). `autonobg resolve --all` or `--items <ids>` processes clips without the window.

---

## Models

| Model | Id | Size | Prompts | Access | License |
|---|---|---|---|---|---|
| FeyNobg (default) | `feynobg` | 0.3B parameters | No | Open | Apache-2.0 |
| SAM3 | `sam3` | 0.84B parameters | Text, such as "the dog" | Gated | SAM License |

SAM3 is gated: accept the license at [huggingface.co/facebook/sam3](https://huggingface.co/facebook/sam3) and set `HF_TOKEN`.

Find more models on the Hub:

```bash
autonobg models search matting
autonobg models add owner/name
autonobg run clip.mp4 -o out --model hf:owner/name
```

Search results carry a compatibility level: `verified`, `compatible`, `likely`, `unknown`, or `incompatible`. Incompatible repos are refused, and an `unknown` one needs `--force`. Added models are saved in `models.user.json` in the data folder. See [the models page](site/content/models.md).

---

## Commands

| Command | What it does |
|---|---|
| `autonobg` | Open the window |
| `autonobg open [inputs]` | Open the window with inputs queued |
| `autonobg run <inputs> -o <dir>` | Process files, folders, or globs |
| `autonobg models list\|search\|info\|add\|remove\|pull` | Manage models |
| `autonobg doctor` | Check tools and devices |
| `autonobg resolve [--all \| --items <ids>]` | Process Resolve timeline clips |
| `autonobg install-resolve-script` | Install the Resolve script and the watcher |
| `autonobg install-watcher`, `uninstall-watcher` | Add or remove the login watcher (`--dry-run` to preview) |
| `autonobg mcp` | Serve MCP tools over stdio |

The [CLI reference](site/content/cli.md) lists every flag.

## MCP server

```bash
claude mcp add autonobg -- autonobg mcp
```

For a source build, also point the server at your checkout:

```bash
claude mcp add autonobg -e AUTONOBG_RESOURCE_DIR=/path/to/auto-nobg -- /path/to/auto-nobg/dist/autonobg mcp
```

The tools cover processing, model search, Resolve, and diagnostics. See [the MCP page](site/content/mcp.md).

## Environment variables

| Variable | Effect |
|---|---|
| `AUTONOBG_RESOURCE_DIR` | Folder with `models.json`, `worker/` and `resolve/` |
| `AUTONOBG_ACCEL` | Force the PyTorch build: `cpu` or `cu130` |
| `HF_TOKEN` | Hugging Face token, needed for gated models such as SAM3 |
| `HF_HOME` | Move the Hugging Face cache |

---

## Architecture

| Part | Where | Role |
|---|---|---|
| App and CLI | `core/`, `app/`, `gui/`, `mcpsrv/` (Blood) | Window, CLI, MCP server, ffmpeg arguments, job control, Resolve bridge |
| Worker | `worker/` (Python, [nobg](https://pypi.org/project/nobg/)) | Model loading and inference, piping frames through ffmpeg |
| Resolve script | `resolve/` (Lua) | Reads the timeline and imports results from inside Resolve |

The app talks to the worker with JSON-RPC over stdin and stdout: [docs/protocol.md](docs/protocol.md). It talks to Resolve through a file mailbox: [docs/bridge.md](docs/bridge.md).

## Documentation

The [docs site](https://not-lain.github.io/auto-nobg/) covers install, the desktop app, the CLI, models, Resolve, and MCP. It is generated by Blood from the sources in `site/` and published to GitHub Pages from `main`.

To develop auto-nobg, read [CONTRIBUTING.md](CONTRIBUTING.md).

## License

auto-nobg is [MIT](LICENSE) licensed. The models and libraries it downloads keep their own licenses:

- [nobg](https://pypi.org/project/nobg/) and FeyNobg: Apache-2.0.
- SAM3: Meta's [SAM License](https://huggingface.co/facebook/sam3/blob/main/LICENSE). Read it before you use SAM3.
- ffmpeg is a separate program you install. Its license depends on the build.

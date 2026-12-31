# Install

## Platforms

| Platform | Status | Acceleration |
|---|---|---|
| Windows x64 | Works and was tested on real hardware. Blood marks its Windows support as **experimental** | NVIDIA CUDA, else CPU |
| Linux x64 | Has a CI build. **Not verified on hardware yet** | NVIDIA CUDA, else CPU |
| Linux arm64 | Has a release build job. **Not verified on hardware yet** | NVIDIA CUDA, else CPU |
| macOS on Apple Silicon (15 or newer) | Has a CI build. **Not verified on hardware yet** | MPS |
| macOS on Intel | **Not supported** | None |

Intel Macs cannot run auto-nobg. The model library depends on `transformers` 5, which needs PyTorch 2.4 or newer. The last PyTorch release for Intel Macs is 2.2.2.

## Requirements

- [uv](https://docs.astral.sh/uv/), which installs Python and the worker's packages.
- `ffmpeg` and `ffprobe` on `PATH`, or next to the `autonobg` binary.
- [Blood](https://github.com/anomalyco/blood) 0.0.28 to build from source. Blood changes without backward compatibility, so use that exact version.
- Clang 16 or newer on macOS and Windows, and Clang 19 or newer on Linux.
- On Linux, the desktop window also needs wgpu-native v29 and a Vulkan driver. The command line does not.
- An NVIDIA GPU or Apple Silicon is strongly recommended. The CPU works and is slow.
- DaVinci Resolve, only for the [Resolve integration](resolve.md).

## Download a release

1. Download the archive for your platform from the [latest release](https://github.com/not-lain/auto-nobg/releases/latest).
2. Check it against `SHA256SUMS.txt` from the same release.
3. Unpack it and run `bin/autonobg doctor`.

Release builds are unsigned, so macOS Gatekeeper and Windows SmartScreen warn on first launch. The Linux archives are command line only, because the desktop window needs wgpu-native at build time. Build from source for the Linux window.

## Build from source

```sh
git clone https://github.com/not-lain/auto-nobg
cd auto-nobg
./scripts/setup-dev.sh
```

On Windows, run `.\scripts\setup-dev.ps1` instead. The script installs the pinned Blood, sets up the worker, and lists any missing system tools. Then build with the `PATH` that the script prints:

```sh
blood build app.main --release -o dist/autonobg
./dist/autonobg doctor
```

On Windows, Blood also needs `lld-link`, the Visual Studio C++ Build Tools with the Windows SDK, and PowerShell. Put LLVM's `bin` folder on `PATH` before you build.

## The first run is slow

The first command that starts the Python worker installs PyTorch and the other packages into the data folder. The NVIDIA (CUDA) build of PyTorch is several gigabytes, so the install can take many minutes. Later runs reuse it.

The first use of a model also downloads its weights. FeyNobg is about 885 MB. To download them ahead of time, run `autonobg models pull feynobg`.

`autonobg doctor` starts the worker, so it is a good first command. It prints the tools it found, the accelerator, and the worker's versions.

## Where files go

| What | Location |
|---|---|
| Data folder, Windows | `%LOCALAPPDATA%\com.autonobg` |
| Data folder, macOS | `~/Library/Application Support/com.autonobg` |
| Data folder, Linux | `$XDG_DATA_HOME/com.autonobg`, else `~/.local/share/com.autonobg` |
| Worker virtual environment | `worker-venv` in the data folder |
| Models you added | `models.user.json` in the data folder |
| Model weights | The Hugging Face cache (`HF_HOME` moves it) |

## Environment variables

| Variable | Effect |
|---|---|
| `AUTONOBG_RESOURCE_DIR` | Folder that holds `models.json`, `worker/`, and `resolve/` |
| `AUTONOBG_ACCEL` | Force the PyTorch build: `cpu` or `cu130` |
| `AUTONOBG_WORKER_STALL_S` | Seconds of silence after which the app stops the worker |
| `HF_TOKEN` | Hugging Face token, needed for gated models such as SAM3 |
| `HF_HOME` | Move the Hugging Face cache |

Without `AUTONOBG_RESOURCE_DIR`, the app looks in `../share/autonobg` next to the binary, then in the current folder and its parents.

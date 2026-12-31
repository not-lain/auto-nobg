# Background removal that never leaves your machine

auto-nobg cuts the background out of video clips and images. You can use it from a desktop app, a command line, DaVinci Resolve, or an AI agent. The model runs on your computer, and your footage is never uploaded. The network is used to install packages and to download model weights.

> auto-nobg is early software, built on a pre-release language. Windows x64 is the only platform tried on real hardware. Read the [platform table](install.md#platforms) before you rely on it.

[![The auto-nobg window with an empty queue, the model picker, and the output settings](img/app-empty.png)](img/app-empty.png)

## Ways to use it

- **[Desktop app](app.md):** queue files and folders, pick a model, and press **Start**.
- **[Command line](cli.md):** process folders and globs, and get a JSON summary.
- **[DaVinci Resolve](resolve.md):** run **Workspace > Scripts > AutoNobg** and get the cutouts back on a track above the source.
- **[MCP server](mcp.md):** let an AI agent do the same work.

## Three outputs

| Output | Format | File name for `clip.mp4` | Use it for |
|---|---|---|---|
| Cutout movie | ProRes 4444 with alpha, with the source audio | `clip_nobg.mov` | Dropping onto a timeline |
| PNG sequence | RGBA PNG frames | `clip_nobg_png/clip_nobg_000000.png` | Compositors and image tools |
| Matte | ProRes 422 HQ, grayscale picture | `clip_matte.mov` | Keying and grading with your own composite |

A still image gives `<name>_nobg.png` for the PNG output.

## Models

| Model | Id | Prompts | Access | License |
|---|---|---|---|---|
| FeyNobg (default) | `feynobg` | No | Open | Apache-2.0 |
| SAM3 | `sam3` | Text, such as "the dog" | Gated on Hugging Face | SAM License |

Start with FeyNobg. Use SAM3 when you want to name the thing to keep. Its edges are softer. You can also [search the Hugging Face Hub](models.md) and add other compatible models.

## Speed

On a laptop with an RTX 5080, FeyNobg processed 1080p video at about 4 frames per second. Treat that as a rough figure from one machine. A one-minute clip at 30 fps takes several minutes.

## Next

[Install](install.md), then follow the [quick start](quickstart.md).

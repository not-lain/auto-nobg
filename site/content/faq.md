# FAQ

## Is my footage uploaded anywhere?

No. The model runs on your computer. The network is used to install packages, search the Hub, and download models. If an AI agent drives the [MCP server](mcp.md), the agent's provider sees what the agent sends, such as file paths.

## Do I need a GPU?

No, but the CPU is slow. NVIDIA GPUs use CUDA, and Apple Silicon uses MPS. Choose with `--device` or under **DEVICE** in the app.

## How fast is it?

On a laptop with an RTX 5080, FeyNobg processed 1080p video at about 4 frames per second. Your speed depends on the GPU, the resolution, and the model.

## Why does the first run take so long?

It installs PyTorch and downloads the model. See [the first run](install.md#the-first-run-is-slow).

## Which model should I use?

Start with `feynobg`. Use `sam3` when you want to name the subject. You can [add others from the Hub](models.md#search-the-hub).

## Why does SAM3 fail with `MODEL_GATED`?

Hugging Face refused the download. Accept the license at [huggingface.co/facebook/sam3](https://huggingface.co/facebook/sam3) and set `HF_TOKEN`.

## I ran out of GPU memory

Keep the batch size at 1, or use `--device cpu`.

## Is the audio kept?

The ProRes 4444 movie keeps the source audio. The matte and the PNG sequence have none.

## Edges flicker between frames

The model looks at one frame at a time. Try `--smooth 0.3`, or raise **Temporal smoothing** in the app. Smoothing can leave trails on fast motion.

## Does it work with Premiere or After Effects?

There is no plugin for them. Import the ProRes 4444 movie or the PNG sequence.

## Why does it not run on my Intel Mac?

See [the platform table](install.md#platforms).

## What is Blood?

The [language](https://github.com/anomalyco/blood) that the app and this site are written in. It is pre-release, so the version is pinned to 0.0.28.

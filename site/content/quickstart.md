# Quick start

In this tutorial you cut the background out of one clip, then try the desktop app. Finish [Install](install.md) first.

## Check your setup

```sh
autonobg doctor
```

The output lists paths for `ffmpeg`, `ffprobe`, and `uv`, and a `worker` section with your accelerator. The first run installs PyTorch, so [expect a wait](install.md#the-first-run-is-slow).

## Cut out a clip

```sh
autonobg run clip.mp4 -o out
```

Progress lines appear while it works. When it finishes, `out/clip_nobg.mov` is a ProRes 4444 movie with alpha and the source audio. Drop it on a timeline above another clip to see the cutout.

## Use the desktop app

1. Run `autonobg` with no arguments.
2. Press **Add files...**.
3. Leave **FeyNobg** selected.
4. Press **Start**.

The row for your clip changes to **Done**. The [desktop app page](app.md) explains the other controls.

## Next steps

- [Process a whole folder](cli.md#batches).
- [Keep one named subject with SAM3](models.md#sam3-prompts).
- [Set up DaVinci Resolve](resolve.md).
- [Connect an AI agent](mcp.md).

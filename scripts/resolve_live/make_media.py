#!/usr/bin/env python3
"""Generate the test clips with ffmpeg. Safe to run again: existing files are kept."""

import argparse
import shutil
import subprocess
import sys

import common

SOURCE = (
    f"color=c=0x101018:s=1920x1080:r={common.FPS}:d=3[bg];"
    f"color=c=0xf0c040:s=420x420:r={common.FPS}:d=3[box];"
    "[bg][box]overlay=x='200+t*380':y='330+120*sin(t*2)':shortest=1,format=yuv420p"
)


def _ffmpeg(args: list[str], out) -> None:
    if out.exists():
        return
    partial = out.with_name("partial_" + out.name)
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args, str(partial)], check=True)
    partial.replace(out)


def make() -> dict:
    """clip_a, clip_b (same picture, retimed inside Resolve) and clip_half (retimed by ffmpeg)."""
    if not shutil.which("ffmpeg"):
        raise common.Unavailable("ffmpeg is not on PATH")
    common.WORK_DIR.mkdir(parents=True, exist_ok=True)
    a = common.WORK_DIR / "clip_a.mp4"
    b = common.WORK_DIR / "clip_b.mp4"
    half = common.WORK_DIR / "clip_half.mp4"
    _ffmpeg(["-filter_complex", SOURCE, "-c:v", "libx264", "-crf", "18"], a)
    _ffmpeg(["-i", str(a), "-c", "copy"], b)
    _ffmpeg(["-i", str(a), "-vf", f"setpts=2*PTS,fps={common.FPS}", "-c:v", "libx264", "-crf", "18"], half)
    return {"a": str(a), "b": str(b), "half": str(half)}


def main() -> int:
    argparse.ArgumentParser(description=__doc__).parse_args()
    try:
        for name, path in make().items():
            print(f"{name}: {path}")
    except (common.Unavailable, subprocess.CalledProcessError) as e:
        print(e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

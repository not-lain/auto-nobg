"""Shared by the live-test scripts: names, the state file, and the Resolve connection."""

import json
import os
import sys
from pathlib import Path

import bridge_ping

PROJECT_PREFIX = "autonobg-live-test-"
TIMELINE_NAME = "autonobg-live"
RESULT_BIN = "auto-nobg"
MATTE_TRACK = "auto-nobg matte"
FPS = 24
CLIP_FRAMES = 72
# Clip B starts this many frames after the timeline start, leaving a gap after A.
CLIP_B_OFFSET = 96

WORK_DIR = Path(bridge_ping.data_local()) / "com.autonobg" / "resolve-live-test"
STATE_FILE = WORK_DIR / "state.json"


class Unavailable(Exception):
    """A prerequisite is missing. Scripts exit 2."""


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def save_state(state: dict) -> None:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def connect():
    """The external scripting API. Needs Resolve running, and on 21.1 needs Studio."""
    program_data = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
    modules = os.environ.get("RESOLVE_SCRIPT_API") or os.path.join(
        program_data, "Blackmagic Design", "DaVinci Resolve", "Support", "Developer", "Scripting"
    )
    sys.path.append(os.path.join(modules, "Modules"))
    try:
        import DaVinciResolveScript as dvr
    except ImportError as e:
        raise Unavailable(f"cannot import DaVinciResolveScript: {e}") from e
    resolve = dvr.scriptapp("Resolve")
    if resolve is None:
        raise Unavailable(
            "scriptapp('Resolve') returned None. Either Resolve is not running, or this edition "
            "or preference blocks external scripting. See README.md, 'Free edition'."
        )
    return resolve


def items_in(timeline, track: int) -> list:
    return timeline.GetItemListInTrack("video", track) or []

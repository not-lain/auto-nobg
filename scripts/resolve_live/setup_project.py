#!/usr/bin/env python3
"""Create the throwaway Resolve project the live test runs in (external scripting API)."""

import argparse
import datetime
import json
import subprocess
import sys

import common
import make_media


def open_test_project(manager, switch: bool) -> dict:
    """Load the recorded test project, or create a new one. Returns the state."""
    state = common.load_state()
    current = manager.GetCurrentProject()
    current_name = current.GetName() if current else None
    ours = current_name is None or current_name.startswith(common.PROJECT_PREFIX)
    if not ours and current_name != "Untitled Project" and not switch:
        raise common.Unavailable(
            f"'{current_name}' is open. Save it, then pass --switch-project. "
            "This script never saves or edits it."
        )
    manager.GotoRootFolder()
    name = state.get("project", "")
    if name.startswith(common.PROJECT_PREFIX) and name in (manager.GetProjectListInCurrentFolder() or []):
        if current_name != name and not manager.LoadProject(name):
            raise common.Unavailable(f"Resolve could not load {name}")
        return state
    name = common.PROJECT_PREFIX + datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    project = manager.CreateProject(name)
    if not project:
        raise common.Unavailable(f"Resolve could not create the project {name}")
    state = {"project": name, "previous_project": None if ours else current_name}
    # Recorded before anything can fail, so teardown can always find the project.
    common.save_state(state)
    for key, value in (
        ("timelineFrameRate", str(common.FPS)),
        ("timelineResolutionWidth", "1920"),
        ("timelineResolutionHeight", "1080"),
    ):
        if not project.SetSetting(key, value):
            print(f"warning: Resolve rejected {key}={value}", file=sys.stderr)
    return state


def find_timeline(project):
    for index in range(1, int(project.GetTimelineCount()) + 1):
        timeline = project.GetTimelineByIndex(index)
        if timeline.GetName() == common.TIMELINE_NAME:
            return timeline
    return None


def import_one(pool, path: str):
    imported = pool.ImportMedia([path])
    if not imported:
        raise common.Unavailable(f"Resolve could not import {path}")
    return imported[0]


def append(pool, media, record_frame: int, frames: int):
    items = pool.AppendToTimeline([{
        "mediaPoolItem": media,
        "startFrame": 0,
        "endFrame": frames - 1,
        "recordFrame": record_frame,
        "trackIndex": 1,
        "mediaType": 1,
    }])
    if not items or items[0] is None or items[0].GetStart() is None:
        raise common.Unavailable(f"Resolve did not place a clip at frame {record_frame}")
    return items[0]


def retime_half(item) -> bool:
    """TimelineItem.SetSpeed exists from Resolve 21.1."""
    set_speed = getattr(item, "SetSpeed", None)
    if not callable(set_speed):
        return False
    if not set_speed({"Percentage": 50.0, "RippleTimeline": False}):
        return False
    speed = (item.GetSpeed() or {}).get("Percentage")
    return speed is not None and abs(speed - 50.0) < 0.01


def build_timeline(project, media_paths: dict, state: dict) -> None:
    pool = project.GetMediaPool()
    stale = find_timeline(project)
    if stale is not None:
        # A half-built timeline from an interrupted run of this script.
        pool.DeleteTimelines([stale])
    pool.SetCurrentFolder(pool.GetRootFolder())
    media_a = import_one(pool, media_paths["a"])
    media_b = import_one(pool, media_paths["b"])
    timeline = pool.CreateEmptyTimeline(common.TIMELINE_NAME)
    if not timeline or not project.SetCurrentTimeline(timeline):
        raise common.Unavailable("Resolve could not create the timeline")
    start = int(timeline.GetStartFrame())
    item_a = append(pool, media_a, start, common.CLIP_FRAMES)
    item_b = append(pool, media_b, start + common.CLIP_B_OFFSET, common.CLIP_FRAMES)
    retime = "SetSpeed 50%"
    if not retime_half(item_b):
        retime = "ffmpeg-slowed file (SetSpeed unavailable, clip B is not retimed inside Resolve)"
        timeline.DeleteClips([item_b], False)
        item_b = append(pool, import_one(pool, media_paths["half"]), start + common.CLIP_B_OFFSET,
                        2 * common.CLIP_FRAMES)
    state["items"] = [
        {"label": label, "item_id": item.GetUniqueId(), "start": int(item.GetStart()),
         "end": int(item.GetEnd()), "stem": item.GetName().rsplit(".", 1)[0]}
        for label, item in (("a", item_a), ("b", item_b))
    ]
    state["clip_b_retime"] = retime
    state["timeline"] = common.TIMELINE_NAME


def setup(resolve, media_paths: dict, switch: bool) -> dict:
    manager = resolve.GetProjectManager()
    state = open_test_project(manager, switch)
    project = manager.GetCurrentProject()
    if not project or project.GetName() != state["project"]:
        raise common.Unavailable("the open project is not the test project, stopping")
    timeline = find_timeline(project)
    present = set()
    if timeline is not None:
        present = {i.GetUniqueId() for i in common.items_in(timeline, 1)}
    wanted = {i["item_id"] for i in state.get("items", [])}
    if wanted and wanted <= present:
        project.SetCurrentTimeline(timeline)
    else:
        build_timeline(project, media_paths, state)
    common.save_state(state)
    manager.SaveProject()
    resolve.OpenPage("edit")
    return state


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--switch-project", action="store_true",
                        help="allow leaving the open project (save it first)")
    args = parser.parse_args()
    try:
        state = setup(common.connect(), make_media.make(), args.switch_project)
    except (common.Unavailable, subprocess.CalledProcessError) as e:
        print(e, file=sys.stderr)
        return 2
    print(json.dumps(state, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

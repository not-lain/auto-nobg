#!/usr/bin/env python3
"""Drive `autonobg resolve` against the test project and assert what landed on the timeline."""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import bridge_ping
import common

REPO = Path(__file__).resolve().parents[2]
DEFAULT_APP_ARGS = ["resolve", "--model", "fake", "--format", "mov,matte"]


class Report:
    def __init__(self):
        self.data = {"checks": []}

    def check(self, name: str, status: str, detail: str = "") -> None:
        self.data["checks"].append({"name": name, "status": status, "detail": detail})

    def expect(self, name: str, passed: bool, detail: str = "") -> None:
        self.check(name, "pass" if passed else "fail", detail)

    def finish(self) -> int:
        statuses = [c["status"] for c in self.data["checks"]]
        self.data["ok"] = bool(statuses) and "fail" not in statuses
        self.data["skipped"] = statuses.count("skip")
        common.WORK_DIR.mkdir(parents=True, exist_ok=True)
        text = json.dumps(self.data, indent=2)
        (common.WORK_DIR / "report.json").write_text(text + "\n", encoding="utf-8")
        print(text)
        return 0 if self.data["ok"] else 1


def find_app() -> str:
    from_env = os.environ.get("AUTONOBG_BIN")
    candidates = [from_env] if from_env else [str(REPO / "dist" / "autonobg.exe"), "C:/tmp/autonobg.exe"]
    for path in candidates:
        if os.path.isfile(path):
            return path
    raise common.Unavailable(f"autonobg binary not found, looked at: {', '.join(candidates)}")


def wait_for_bridge(seconds: float) -> dict:
    deadline = time.monotonic() + seconds
    print(f"waiting for the bridge (Workspace > Scripts > AutoNobg), up to {seconds:.0f}s", file=sys.stderr)
    while True:
        try:
            return bridge_ping.call("Ping", timeout=10)
        except bridge_ping.BridgeError as e:
            if time.monotonic() >= deadline:
                raise common.Unavailable(str(e)) from e
            time.sleep(1)


def timecode(frame: int) -> str:
    seconds, frames = divmod(frame, common.FPS)
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}:{frames:02d}"


def move_playhead(resolve, source: dict) -> None:
    """`autonobg resolve` processes the clip under the playhead."""
    middle = (source["start"] + source["end"]) // 2
    if resolve is None:
        input(f"Put the playhead over clip {source['label'].upper()} "
              f"(timecode {timecode(middle)}) on the Edit page, then press Enter. ")
        return
    timeline = resolve.GetProjectManager().GetCurrentProject().GetCurrentTimeline()
    timeline.SetCurrentTimecode(timecode(middle))


def under_playhead(info: dict) -> list:
    return [i["item_id"] for i in info["items"] if i["selected"]]


def check_timeline(report: Report, label: str, source: dict, before: dict, after: dict) -> None:
    known = {i["item_id"] for i in before["items"]}
    cutouts = [i for i in after["items"] if i["item_id"] not in known and "_nobg" in i["name"]]
    above = [i for i in cutouts if i["track"] > 1]
    report.expect(f"{label}: one new cutout above the source", len(cutouts) == 1 and len(above) == 1,
                  json.dumps(cutouts))
    report.expect(f"{label}: cutout record start equals source start",
                  bool(above) and above[0]["start"] == source["start"],
                  f"source {source['start']}, cutout {[i['start'] for i in above]}")
    report.expect(f"{label}: cutout record end equals source end",
                  bool(above) and above[0]["end"] == source["end"],
                  f"source {source['end']}, cutout {[i['end'] for i in above]}")
    mattes = [t for t in after["tracks"] if t["name"] == common.MATTE_TRACK]
    report.expect(f"{label}: matte track exists and is disabled",
                  bool(mattes) and not any(t["enabled"] for t in mattes), json.dumps(mattes))


def check_resolve_objects(report: Report, resolve, label: str, source: dict, stem: str) -> None:
    """Checks only the external API can make: media pool contents and the disabled track's items."""
    project = resolve.GetProjectManager().GetCurrentProject()
    root = project.GetMediaPool().GetRootFolder()
    names = [c.GetName() for f in root.GetSubFolderList() or [] if f.GetName() == common.RESULT_BIN
             for c in f.GetClipList() or []]
    report.expect(f"{label}: media pool has {stem}_nobg.mov in bin {common.RESULT_BIN}",
                  any(n.startswith(stem) and n.endswith("_nobg.mov") for n in names), ", ".join(names))
    timeline = project.GetCurrentTimeline()
    starts = [int(i.GetStart())
              for track in range(1, int(timeline.GetTrackCount("video")) + 1)
              if timeline.GetTrackName("video", track) == common.MATTE_TRACK
              for i in common.items_in(timeline, track)]
    report.expect(f"{label}: matte item starts with its source", source["start"] in starts, str(starts))


def run(args, report: Report) -> None:
    state = common.load_state()
    if not state.get("items"):
        raise common.Unavailable(f"no test project recorded in {common.STATE_FILE}; run setup first")
    app = find_app()
    resolve = None
    if not args.no_api:
        resolve = common.connect()
    report.data.update(mode="bridge only" if resolve is None else "external API", app=app,
                       project=state["project"], clip_b_retime=state.get("clip_b_retime"))
    report.data["ping"] = wait_for_bridge(args.wait)

    env = {**os.environ, "AUTONOBG_ALLOW_FAKE": "1"}
    env.setdefault("AUTONOBG_RESOURCE_DIR", str(REPO))
    for source in state["items"]:
        label = f"clip {source['label']}"
        info = bridge_ping.call("GetTimelineInfo")
        # Never process a project this test did not create.
        if info.get("project") != state["project"]:
            raise common.Unavailable(f"Resolve has '{info.get('project')}' open, not {state['project']}")
        move_playhead(resolve, source)
        before = bridge_ping.call("GetTimelineInfo")
        if under_playhead(before) != [source["item_id"]]:
            report.check(f"{label}: playhead is over the source", "fail", str(under_playhead(before)))
            continue
        out = common.WORK_DIR / "out" / f"{state['project']}-{source['label']}-{int(time.time())}"
        command = [app, *args.app_args, "-o", str(out)]
        print(" ".join(command), file=sys.stderr)
        try:
            done = subprocess.run(command, env=env, capture_output=True, text=True,
                                  errors="replace", timeout=args.app_timeout)
        except subprocess.TimeoutExpired:
            report.check(f"{label}: autonobg resolve finished", "fail", f"timeout {args.app_timeout}s")
            continue
        report.expect(f"{label}: autonobg resolve exits 0", done.returncode == 0,
                      f"exit {done.returncode}\n{(done.stdout + done.stderr)[-2000:]}")
        check_timeline(report, label, source, before, bridge_ping.call("GetTimelineInfo"))
        if resolve is None:
            report.check(f"{label}: media pool has the _nobg.mov", "skip",
                         "needs the external API; run live_in_app.lua verify")
        else:
            check_resolve_objects(report, resolve, label, source, source["stem"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-api", action="store_true",
                        help="free edition: check through the mailbox only and move the playhead by hand")
    parser.add_argument("--wait", type=float, default=300, help="seconds to wait for the bridge")
    parser.add_argument("--app-timeout", type=float, default=900, help="seconds per autonobg run")
    parser.add_argument("--app-args", type=str.split, default=DEFAULT_APP_ARGS,
                        help=f"arguments before -o (default: '{' '.join(DEFAULT_APP_ARGS)}')")
    args = parser.parse_args()
    report = Report()
    try:
        run(args, report)
    except (common.Unavailable, bridge_ping.BridgeError) as e:
        report.check("run", "fail", str(e))
    return report.finish()


if __name__ == "__main__":
    sys.exit(main())

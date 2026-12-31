#!/usr/bin/env python3
"""Close and delete the test project recorded by setup, and nothing else."""

import argparse
import shutil
import sys

import common


def teardown(resolve, state: dict) -> None:
    name = state.get("project", "")
    if not name.startswith(common.PROJECT_PREFIX):
        raise common.Unavailable(f"refusing to delete '{name}': not a {common.PROJECT_PREFIX}* project")
    manager = resolve.GetProjectManager()
    current = manager.GetCurrentProject()
    if current and current.GetName() == name:
        if not manager.CloseProject(current):
            raise common.Unavailable(f"Resolve could not close {name}")
    manager.GotoRootFolder()
    if name in (manager.GetProjectListInCurrentFolder() or []):
        if not manager.DeleteProject(name):
            raise common.Unavailable(f"Resolve could not delete {name}")
        print(f"deleted {name}")
    else:
        print(f"{name} is already gone")
    previous = state.get("previous_project")
    if previous and not manager.LoadProject(previous):
        print(f"could not reopen '{previous}', open it from the Project Manager", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep-files", action="store_true", help="keep the generated media and reports")
    args = parser.parse_args()
    state = common.load_state()
    if not state:
        print("nothing to tear down")
        return 0
    try:
        teardown(common.connect(), state)
    except common.Unavailable as e:
        print(e, file=sys.stderr)
        return 2
    if args.keep_files:
        common.STATE_FILE.unlink()
    else:
        shutil.rmtree(common.WORK_DIR, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

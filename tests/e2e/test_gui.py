"""The window that `autonobg` with no arguments opens. Windows only for now."""

from __future__ import annotations

import os
import subprocess
import time

import pytest

import harness

pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(os.name != "nt", reason="the GUI driver (uidrive.py) is Windows only"),
]


def test_gui_opens_and_draws(binary, tmp_path):
    import numpy as np
    from PIL import Image

    import uidrive

    log = tmp_path / "gui.log"
    with log.open("wb") as out:
        proc = harness.popen(
            [binary], env=harness.app_env(), cwd=tmp_path,
            stdin=subprocess.DEVNULL, stdout=out, stderr=out,
        )  # fmt: skip
    try:
        deadline = time.monotonic() + 30
        window = None
        while window is None and time.monotonic() < deadline:
            assert proc.poll() is None, (
                f"autonobg exited {proc.returncode} without opening a window:\n"
                + log.read_text(errors="replace")[-2000:]
            )
            window = next((w for w in uidrive.windows_of(proc.pid) if w[1]), None)
            time.sleep(0.2)
        assert window, "no titled window after 30 s"
        handle, title = window
        assert "nobg" in title.lower(), f"unexpected window title {title!r}"

        shot = tmp_path / "gui.png"
        # The first frames can still be blank.
        for _ in range(10):
            time.sleep(0.5)
            uidrive.shot(handle, str(shot))
            pixels = np.asarray(Image.open(shot), dtype=np.float32)
            if pixels.std() > 8:
                break
        assert pixels.std() > 8, f"blank window, pixel std {pixels.std():.1f} ({shot})"
    finally:
        harness.kill_tree(proc)

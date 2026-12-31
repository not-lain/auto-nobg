"""A Ctrl-C meant for the terminal must not stop the worker or its ffmpeg children."""

import os
import signal
import subprocess
import sys
import time

from conftest import Worker, job_params, needs_ffmpeg, slow_decode

# Windows delivers console events per console, so this runs in a console of its own,
# starts the worker there on the test's pipes, and presses Ctrl-C when asked. An
# unprotected `bystander` shows that the event really was delivered.
CONSOLE = """
import ctypes, os, signal, subprocess, sys, time
kernel32 = ctypes.windll.kernel32
kernel32.SetConsoleCtrlHandler(None, False)
pipes = dict(stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr)
worker = subprocess.Popen([sys.executable, "-m", "auto_nobg_worker"], **pipes)
sleep = [sys.executable, "-c", "import time; time.sleep(120)"]
bystander = subprocess.Popen(sleep, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
trigger = sys.argv[1]
while not os.path.exists(trigger):
    if worker.poll() is not None:
        sys.exit(worker.returncode)
    time.sleep(0.05)
signal.signal(signal.SIGINT, signal.SIG_IGN)
kernel32.GenerateConsoleCtrlEvent(0, 0)
try:
    bystander.wait(30)
    result = "delivered"
except subprocess.TimeoutExpired:
    bystander.kill()
    result = "not delivered"
with open(trigger + ".done", "w") as done:
    done.write(result)
sys.exit(worker.wait())
"""


def start(tmp_path):
    """A worker, and a function that interrupts its process group or console."""
    if sys.platform != "win32":
        worker = Worker(start_new_session=True)
        return worker, lambda: os.killpg(worker.proc.pid, signal.SIGINT)

    script, trigger = tmp_path / "console.py", tmp_path / "trigger"
    script.write_text(CONSOLE)
    argv = (sys.executable, str(script), str(trigger))
    worker = Worker(argv, creationflags=subprocess.CREATE_NO_WINDOW)

    def interrupt():
        trigger.touch()
        done = tmp_path / "trigger.done"
        deadline = time.monotonic() + 60
        while not (done.exists() and done.read_text()):
            assert time.monotonic() < deadline, "no Ctrl-C was sent"
            time.sleep(0.05)
        assert done.read_text() == "delivered"

    return worker, interrupt


@needs_ffmpeg
def test_interrupt_leaves_the_worker_and_its_job_running(clip, tmp_path):
    worker, interrupt = start(tmp_path)
    try:
        params = job_params(clip, tmp_path / "out")
        slow_decode(params)
        job = worker.send("job.run", params)

        def frames_done() -> int:
            message = worker.message()
            assert "id" not in message, message
            return message["params"]["done"] if message["params"]["stage"] == "infer" else 0

        done = 0
        while done < 8:
            done = frames_done()
        interrupt()
        # Well past what was already in the pipes: the children are still alive.
        target = done + 96
        while done < target:
            done = max(done, frames_done())
        cancel = worker.send("job.cancel", {"job_id": "j1"})
        assert worker.response(cancel)["result"]["cancelled"] is True
        assert worker.response(job)["error"]["data"]["kind"] == "CANCELLED"
        assert worker.call("shutdown")["result"] == {}
        assert worker.proc.wait(timeout=30) == 0
    finally:
        worker.proc.kill()
        worker.proc.wait()
    assert not (tmp_path / "out").exists()

"""The stdio JSON-RPC loop. stdout carries protocol messages only, logs go to stderr."""

from __future__ import annotations

import logging
import os
import platform
import signal
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from importlib.metadata import version
from typing import IO, Any

from . import __version__, devices, hub, models, pipeline
from .protocol import (
    ErrorKind,
    Request,
    WorkerError,
    encode_message,
    error_message,
    notification,
    parse_job,
    parse_request,
    parse_search,
    require_str,
    result_message,
)

SHUTDOWN_GRACE_S = 10.0
log = logging.getLogger("auto_nobg_worker")


def _claim_stdio() -> tuple[IO[bytes], IO[bytes]]:
    """Keep private handles for the protocol and point fd 0 at null, fd 1 at stderr.

    Libraries and ffmpeg can then never read requests or write into the protocol stream.
    It also avoids a Windows hang, where loading a DLL touches a stdin that another
    thread is blocked reading.
    """
    protocol_in = os.fdopen(os.dup(0), "rb")
    protocol_out = os.fdopen(os.dup(1), "wb")
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    os.dup2(2, 1)
    return protocol_in, protocol_out


@dataclass(frozen=True)
class _Running:
    """The one running long request."""

    thread: threading.Thread
    request_id: int
    job_id: str
    cancel: pipeline.CancelToken
    cancellable: bool


class Server:
    """Reads requests on the calling thread.

    `job.run` and `models.pull` run on the job thread. Requests that wait on the Hub get a
    thread each, so reading never stalls.
    """

    def __init__(self, out: IO[bytes]) -> None:
        self._out = out
        self._write_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._busy: _Running | None = None
        self._queries: dict[int, threading.Thread] = {}

    def send(self, message: dict[str, Any]) -> None:
        data = encode_message(message)
        with self._write_lock:
            try:
                self._out.write(data)
                self._out.flush()
            except OSError:
                log.warning("the app closed stdout, dropping a message")

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self.send(notification(method, params))

    def serve(self, lines: IO[bytes]) -> None:
        """Handle requests until `shutdown` or end of stream."""
        for line in lines:
            if not line.strip():
                continue
            request = None
            try:
                request = parse_request(line)
                if request.method == "shutdown":
                    self.stop()
                    self.send(result_message(request.id, {}))
                    return
                method = METHODS.get(request.method)
                if method is None:
                    message = f"unknown method: {request.method}"
                    raise WorkerError(ErrorKind.METHOD_NOT_FOUND, message)
                method.handle(self, request, method.cancellable)
            except Exception as exc:
                request_id = request.id if request else None
                self.send(error_message(request_id, pipeline.classify(exc, "")))
        self.stop()

    def stop(self) -> None:
        self._stop_queries()
        self._stop_job()

    def _stop_queries(self) -> None:
        deadline = time.monotonic() + SHUTDOWN_GRACE_S
        with self._state_lock:
            threads = list(self._queries.values())
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        with self._state_lock:
            for request_id in self._queries:
                self.send(error_message(request_id, pipeline.cancelled()))
            self._queries.clear()

    def _stop_job(self) -> None:
        with self._state_lock:
            busy = self._busy
        if busy is None:
            return
        busy.cancel.cancel()
        busy.thread.join(SHUTDOWN_GRACE_S)
        with self._state_lock:
            # Still stuck in a model load or a download: answer for it, the process is exiting.
            if self._busy is not None:
                self._busy = None
                self.send(error_message(busy.request_id, pipeline.cancelled()))

    def hello(self, request: Request, cancellable: bool) -> None:
        self.send(result_message(request.id, hello()))

    def models_status(self, request: Request, cancellable: bool) -> None:
        model_id = require_str(request.params, "model_id")
        self._query(request.id, model_id, lambda: models.status(model_id))

    def models_search(self, request: Request, cancellable: bool) -> None:
        search = parse_search(request.params)
        self._query(request.id, "", lambda: hub.search(*search))

    def models_inspect(self, request: Request, cancellable: bool) -> None:
        repo = require_str(request.params, "repo")
        self._query(request.id, f"hf:{repo}", lambda: hub.inspect(repo, models.weight_size))

    def models_pull(self, request: Request, cancellable: bool) -> None:
        model_id = require_str(request.params, "model_id")
        job_id = f"pull:{model_id}"
        self._start(request.id, job_id, cancellable, lambda _: self._pull(model_id, job_id))

    def job_run(self, request: Request, cancellable: bool) -> None:
        spec = parse_job(request.params)
        self._start(
            request.id,
            spec.job_id,
            cancellable,
            lambda cancel: pipeline.run_job(spec, cancel, self.notify),
        )

    def job_cancel(self, request: Request, cancellable: bool) -> None:
        job_id = require_str(request.params, "job_id")
        with self._state_lock:
            busy = self._busy
        found = busy is not None and busy.job_id == job_id and busy.cancellable
        self.send(result_message(request.id, {"job_id": job_id, "cancelled": found}))
        if busy is not None and found:
            busy.cancel.cancel()

    def _query(self, request_id: int, model_id: str, work: Callable[[], dict[str, Any]]) -> None:
        def run() -> None:
            try:
                message = result_message(request_id, work())
            except Exception as exc:
                error = pipeline.classify(exc, model_id)
                log.error("request %s failed: %s\n%s", request_id, error.message, error.detail)
                message = error_message(request_id, error)
            with self._state_lock:
                if self._queries.pop(request_id, None):
                    self.send(message)

        thread = threading.Thread(target=run, daemon=True)
        with self._state_lock:
            self._queries[request_id] = thread
            thread.start()

    def _pull(self, model_id: str, job_id: str) -> dict[str, Any]:
        progress = pipeline.Progress(self.notify, job_id)
        with progress.heartbeat("download"):
            return pipeline.download(
                model_id, lambda report: models.pull(model_id, report), progress
            )

    def _start(
        self,
        request_id: int,
        job_id: str,
        cancellable: bool,
        work: Callable[[pipeline.CancelToken], dict[str, Any]],
    ) -> None:
        cancel = pipeline.CancelToken()

        def run() -> None:
            try:
                message = result_message(request_id, work(cancel))
            except Exception as exc:
                error = pipeline.classify(exc, "")
                log.error("request %s failed: %s\n%s", request_id, error.message, error.detail)
                message = error_message(request_id, error)
            with self._state_lock:
                if self._busy is None:
                    return  # stop() already answered
                self._busy = None
                self.send(message)

        with self._state_lock:
            if self._busy is not None:
                raise WorkerError(ErrorKind.BUSY, f"already running {self._busy.job_id}")
            thread = threading.Thread(target=run, name=job_id, daemon=True)
            self._busy = _Running(thread, request_id, job_id, cancel, cancellable)
            thread.start()


@dataclass(frozen=True)
class _Method:
    handle: Callable[[Server, Request, bool], None]
    # Whether `job.cancel` can stop the long request this starts. A download cannot be.
    cancellable: bool = False


# `shutdown` is not here: it ends the read loop.
METHODS = {
    "hello": _Method(Server.hello),
    "models.status": _Method(Server.models_status),
    "models.search": _Method(Server.models_search),
    "models.inspect": _Method(Server.models_inspect),
    "models.pull": _Method(Server.models_pull),
    "job.run": _Method(Server.job_run, cancellable=True),
    "job.cancel": _Method(Server.job_cancel),
}


def hello() -> dict[str, Any]:
    available = devices.available_devices()
    return {
        "worker_version": __version__,
        "nobg_version": version("nobg"),
        "torch_version": version("torch").split("+")[0],
        "python_version": platform.python_version(),
        "devices": available,
        "default_device": available[0],
        "gpu_name": devices.gpu_name(),
    }


def _ignore_interrupts() -> None:
    """Only the app stops the worker (`job.cancel`, `shutdown`, EOF), so it owns cleanup."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if sys.platform == "win32":
        signal.signal(signal.SIGBREAK, signal.SIG_IGN)


def main() -> None:
    _ignore_interrupts()
    protocol_in, protocol_out = _claim_stdio()
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(levelname)s %(message)s")
    Server(protocol_out).serve(protocol_in)
    sys.stderr.flush()
    # A thread stuck in a download must not keep the process alive.
    os._exit(0)


if __name__ == "__main__":
    main()

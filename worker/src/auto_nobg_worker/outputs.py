"""Staged outputs: encoders write to `staging`, and only success renames it onto `path`."""

from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import time
from collections.abc import Callable
from pathlib import Path

from .protocol import ErrorKind, OutputSpec, WorkerError

RETRY_ATTEMPTS = 20
RETRY_S = 0.1
log = logging.getLogger(__name__)


def locate(path: str) -> tuple[Path, str | None]:
    """(directory, filename regex) of an output path.

    A frame pattern such as `dir/name_%06d.png` is printf style as a whole, so `%%` in
    it is a literal `%`. A plain file path has no regex and is taken literally.
    """
    if not re.search(r"(?<!%)(?:%%)*%0?\d*d", Path(path).name):
        return Path(path).parent, None
    literal = [
        r"\d+"
        if token.endswith("d") and token != "%%" and token.startswith("%")
        else re.escape("%" if token == "%%" else token)
        for token in re.split(r"(%%|%0?\d*d)", Path(path).name)
    ]
    return Path(str(Path(path).parent).replace("%%", "%")), "".join(literal)


def _retry(operation: Callable[[], object]) -> None:
    """Ride out the moment a virus scanner or indexer still holds a file (Windows)."""
    for _ in range(RETRY_ATTEMPTS - 1):
        try:
            operation()
            return
        except PermissionError:
            time.sleep(RETRY_S)
    operation()


def _unlink(file: Path) -> None:
    try:
        _retry(lambda: file.unlink(missing_ok=True))
    except PermissionError as exc:
        log.warning("could not delete partial output %s: %s", file, exc)


def _remove_tree(folder: Path) -> None:
    try:
        if folder.exists():
            _retry(lambda: shutil.rmtree(folder))
    except OSError as exc:
        log.warning("could not delete %s: %s", folder, exc)


class StagedOutput:
    """The files of one output: what a failed job deletes and what a good one renames.

    A movie is one file next to its final path. A PNG sequence is a folder of frames
    next to its final folder.
    """

    def __init__(self, spec: OutputSpec) -> None:
        self._path = spec.path
        self._staging = spec.staging
        final_dir, self._frames = locate(spec.path)
        self._is_folder = (
            self._frames is not None and Path(spec.staging).parent != Path(spec.path).parent
        )
        self._final = final_dir if self._is_folder else Path(spec.path)
        # Without `staging` the encoder writes `path` itself. Files already there are
        # the user's, so a failure leaves them alone.
        self._legacy = spec.staging == spec.path
        # Where the encoder writes. Only a pattern has `%%` to unescape.
        pattern = self._is_folder or self._legacy
        self.folder = locate(spec.staging)[0] if pattern else Path(spec.staging).parent
        self._keep = frozenset(self._staged_files()) if self._legacy else frozenset()

    @property
    def staging_folder(self) -> Path | None:
        """The folder to remove when the job fails, even if an earlier run left it."""
        return self.folder if self._is_folder and not self._legacy else None

    def _staged_files(self) -> list[Path]:
        directory, regex = locate(self._staging)
        if regex is None or (not self._is_folder and not self._legacy):
            return [Path(self._staging)] if Path(self._staging).is_file() else []
        if not directory.is_dir():
            return []
        return [f for f in directory.iterdir() if re.fullmatch(regex, f.name)]

    def prepare(self) -> None:
        """Drop what a killed run left in staging, so it can't end up in this output."""
        if not self._legacy:
            self.discard()

    def discard(self) -> None:
        for file in self._staged_files():
            if file not in self._keep:
                _unlink(file)

    def commit(self) -> None:
        if self._legacy:
            return
        try:
            if self._is_folder:
                self._swap_folder()
            else:
                _retry(lambda: os.replace(self._staging, self._final))
        except OSError as exc:
            message = f"cannot move the finished output to {self._final}, is it in use? {exc}"
            raise WorkerError(ErrorKind.INTERNAL, message, str(exc)) from exc

    def _swap_folder(self) -> None:
        final = self._final
        aside = final.with_name(f".{final.name}.old.partial")
        replacing = final.is_dir()
        if replacing:
            _remove_tree(aside)
            _retry(lambda: os.rename(final, aside))
        try:
            _retry(lambda: os.rename(self.folder, final))
        except OSError:
            if replacing:
                _retry(lambda: os.rename(aside, final))
            raise
        if replacing:
            self._drop_old_folder(aside)

    def _drop_old_folder(self, aside: Path) -> None:
        """Delete the replaced folder, keeping anything in it that is not one of our frames."""
        assert self._frames is not None
        with contextlib.suppress(OSError):
            for entry in list(aside.iterdir()):
                if not re.fullmatch(self._frames, entry.name):
                    target = self._final / entry.name
                    try:
                        _retry(lambda source=entry, to=target: os.rename(source, to))
                    except OSError as exc:
                        log.warning("left %s behind, could not move %s: %s", aside, entry, exc)
                        return
        _remove_tree(aside)

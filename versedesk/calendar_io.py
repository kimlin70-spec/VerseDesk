"""Background reading of calendar files, so a slow or unreachable path never freezes the desktop.

One worker thread ("calendar-read").  ``poll(path)`` asks it to look at a file: it checks the
file's size and modification time and reads it again only when they changed.  Results come
back as the ``loaded`` signal on the GUI thread: (path, CalendarData) or (path, Problem).

The file is only ever opened for reading.
"""

from __future__ import annotations

import logging
import os
import queue
import threading
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

from versedesk.calendar_data import MAX_FILE_BYTES, CalendarFileError, parse_calendar

log = logging.getLogger("versedesk.calendar")

_STOP = object()

Signature = tuple[int, int]  # (size, mtime_ns)


@dataclass(frozen=True)
class Problem:
    """Why there is nothing to show.  ``missing`` = the file is not there (or the folder
    cannot be reached); otherwise it is there but unusable (``detail`` says why)."""

    missing: bool
    detail: str = ""
    transient: bool = False  # locked or being rewritten right now: read again shortly


def _signature(path: str) -> Signature | None:
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return None
    return (st.st_size, st.st_mtime_ns)


def read_file(path: str) -> tuple[Signature | None, object]:
    """(signature it was read at, CalendarData or Problem).  The signature is None when the
    file changed while it was being read (it is read again at the next poll)."""
    before = _signature(path)
    if before is None:
        return None, Problem(True)
    if before[0] > MAX_FILE_BYTES:
        return before, Problem(False, "파일이 너무 큽니다")
    try:
        with open(path, "rb") as f:
            raw = f.read(MAX_FILE_BYTES + 1)
    except FileNotFoundError:
        return None, Problem(True)
    except OSError as e:  # locked by the program writing it, or no permission
        return None, Problem(False, f"열 수 없음 ({e.strerror or e})", transient=True)
    after = _signature(path)
    try:
        data = parse_calendar(raw)
    except CalendarFileError as e:
        if after != before:  # caught half written: try again at the next poll
            return None, Problem(False, str(e), transient=True)
        return before, Problem(False, str(e))
    return (before if after == before else None), data


class CalendarIO(QObject):
    loaded = Signal(str, object)  # path, CalendarData | Problem

    def __init__(self, parent: QObject | None = None, reader=read_file, signature=_signature):
        super().__init__(parent)
        self._read = reader
        self._sig = signature
        self._q: queue.Queue = queue.Queue()
        self._known: dict[str, Signature | None | object] = {}  # worker side: last signature per path
        self._pending: set[str] = set()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._loop, name="calendar-read", daemon=True)
        self._started = False

    def start(self) -> None:
        if not self._started:
            self._started = True
            self._thread.start()

    def stop(self) -> None:
        if self._started:
            self._q.put(_STOP)

    def poll(self, path: str, force: bool = False) -> None:
        """Look at the file again (in the background); ``force`` reads it even if unchanged."""
        self.start()
        with self._lock:
            if path in self._pending and not force:
                return
            self._pending.add(path)
        self._q.put((path, force))

    def _loop(self) -> None:
        while True:
            job = self._q.get()
            if job is _STOP:
                return
            path, force = job
            with self._lock:
                self._pending.discard(path)
            try:
                self._look(path, force)
            except Exception:  # never let the worker die
                log.exception("reading the calendar file %s failed", path)

    def _look(self, path: str, force: bool) -> None:
        sig = self._sig(path)
        unseen = path not in self._known
        if not force and not unseen and sig == self._known[path] and sig is not None:
            return
        if sig is None:
            if not unseen and self._known[path] is None and not force:
                return  # still missing: said so already
            self._known[path] = None
            self.loaded.emit(path, Problem(True))
            return
        read_at, result = self._read(path)
        # Not remembered when the file changed while being read: read again next time.
        self._known[path] = read_at if read_at is not None else ("retry",)
        self.loaded.emit(path, result)


__all__ = ["CalendarIO", "Problem", "read_file"]

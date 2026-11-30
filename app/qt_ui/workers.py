"""Daemon thread worker helper with Qt queued signal delivery."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Signal


class WorkerHandle(QObject):
    """Signals marshaled automatically onto the owning Qt thread."""

    result = Signal(object)
    error = Signal(object)
    progress = Signal(object)
    finished = Signal()

    _active_workers: set["WorkerHandle"] = set()

    def __init__(
        self,
        fn: Callable[..., Any],
        *,
        pass_progress: bool = False,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._fn = fn
        self._pass_progress = pass_progress

    def start(self, name: str = "caxa-qt-worker") -> "WorkerHandle":
        WorkerHandle._active_workers.add(self)
        thread = threading.Thread(
            target=self._run,
            name=name,
            daemon=True,
        )
        thread.start()
        return self

    def _run(self) -> None:
        try:
            if self._pass_progress:
                value = self._fn(lambda *args: self.progress.emit(args if len(args) > 1 else args[0]))
            else:
                value = self._fn()
            self.result.emit(value)
        except Exception as exc:
            self.error.emit(exc)
        finally:
            self.finished.emit()
            WorkerHandle._active_workers.discard(self)


def run_in_daemon(
    fn: Callable[..., Any],
    *,
    on_result: Callable[[Any], None] | None = None,
    on_error: Callable[[Exception], None] | None = None,
    on_progress: Callable[[Any], None] | None = None,
    on_finished: Callable[[], None] | None = None,
    pass_progress: bool = False,
    parent: QObject | None = None,
    name: str = "caxa-qt-worker",
) -> WorkerHandle:
    """Run blocking helper/CAXA work on a daemon thread and deliver results via Qt signals."""
    handle = WorkerHandle(fn, pass_progress=pass_progress, parent=parent)
    if on_result is not None:
        handle.result.connect(on_result)
    if on_error is not None:
        handle.error.connect(on_error)
    if on_progress is not None:
        handle.progress.connect(on_progress)
    if on_finished is not None:
        handle.finished.connect(on_finished)
    return handle.start(name=name)

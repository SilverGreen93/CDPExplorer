"""Extracting on a thread of its own, so the window keeps drawing.

The work itself is :func:`cdpexplorer.extraction.extract_to`, which knows
nothing about Qt.  What lives here is only the handover: run it off the window's
thread, and turn its two callables into signals, so a progress bar can follow
along and a stopped run can be explained.
"""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QThread, pyqtSignal

from ..asset import Asset
from ..chump import SavePolicy
from ..extraction import ExtractionReport, extract_to
from ..filenames import NameStyle

__all__ = ["ExtractWorker", "ExtractionReport"]


class ExtractWorker(QThread):
    """Runs one extraction away from the window's thread.

    The overwrite questions are already answered by the time one of these is
    made: the window asks about the files that are there before starting it, and
    hands the answers in.  Nothing here asks anything.

    :sig progressed: ``(done, total)`` after each asset.
    :sig completed: the :class:`~cdpexplorer.extraction.ExtractionReport` when
        the run is over, or ``None`` if it could not even start.
    :sig failed: one line for each asset that could not be written.
    """

    progressed = pyqtSignal(int, int)
    completed = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(
        self,
        assets: list[Asset],
        directory: str | Path,
        style: NameStyle | None = None,
        answers: dict[Path, SavePolicy] | None = None,
    ) -> None:
        super().__init__()
        self.assets = list(assets)
        self.directory = Path(directory)
        self.style = style or NameStyle()
        self.answers = answers or {}
        self._stopping = False

    def run(self) -> None:  # QThread entry point
        try:
            report = extract_to(
                self.assets,
                self.directory,
                self.style,
                answers=self.answers,
                progress=self.progressed.emit,
                stop=lambda: self._stopping,
            )
        except Exception as exc:  # a thread that dies quietly is worse than one that says why
            self.failed.emit(str(exc))
            self.completed.emit(None)
            return
        for _, message in report.problems:
            self.failed.emit(message)
        self.completed.emit(report)

    def stop(self) -> None:
        """Ask the run to finish at the next asset.

        Stopping is polite rather than immediate: a file being written is
        finished first, so nothing is left half-written.
        """
        self._stopping = True

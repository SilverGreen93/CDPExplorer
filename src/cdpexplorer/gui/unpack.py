"""Unpacking an asset's files on a thread of its own, so the window keeps drawing.

The work itself is :func:`cdpexplorer.unpack.unpack_to`, which knows nothing
about Qt.  What lives here is only the handover: run it off the window's thread,
and turn its two callables into signals, so a progress bar can follow along and a
stopped run can be explained.

The bar counts files rather than assets, because that is what an unpacking
actually writes: one asset of a thousand textures is one asset and a thousand
files, and a bar that moves once for it is a bar that looks stuck.
"""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QThread, pyqtSignal

from ..chump import SavePolicy
from ..filenames import NameStyle
from ..unpack import UnpackReport, UnpackRequest, unpack_to

__all__ = ["UnpackWorker", "UnpackReport"]


class UnpackWorker(QThread):
    """Runs one unpacking away from the window's thread.

    The overwrite questions are already answered by the time one of these is
    made: the window asks about the files that are there before starting it, and
    hands the answers in.  Nothing here asks anything.

    :sig progressed: ``(done, total)`` after each file.
    :sig completed: the :class:`~cdpexplorer.unpack.UnpackReport` when the run is
        over, or ``None`` if it could not even start.
    :sig failed: one line for each file that could not be written.
    """

    progressed = pyqtSignal(int, int)
    completed = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(
        self,
        requests: list[UnpackRequest],
        directory: str | Path,
        style: NameStyle | None = None,
        answers: dict[Path, SavePolicy] | None = None,
        as_text: bool = False,
    ) -> None:
        super().__init__()
        self.requests = list(requests)
        self.directory = Path(directory)
        self.style = style or NameStyle()
        self.answers = answers or {}
        #: whether each asset's settings come out as config.txt rather than config.chump
        self.as_text = as_text
        self._stopping = False

    def run(self) -> None:  # QThread entry point
        try:
            report = unpack_to(
                self.requests,
                self.directory,
                self.style,
                answers=self.answers,
                progress=self.progressed.emit,
                stop=lambda: self._stopping,
                as_text=self.as_text,
            )
        except Exception as exc:  # a thread that dies quietly is worse than one that says why
            self.failed.emit(str(exc))
            self.completed.emit(None)
            return
        for _, message in report.problems:
            self.failed.emit(message)
        self.completed.emit(report)

    def stop(self) -> None:
        """Ask the run to finish at the next file.

        Stopping is polite rather than immediate: a file being written is
        finished first, so nothing is left half-written.
        """
        self._stopping = True

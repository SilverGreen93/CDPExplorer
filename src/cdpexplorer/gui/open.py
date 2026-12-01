"""Reading files in, on a thread of its own, so the window keeps drawing.

:func:`cdpexplorer.chump.read_assets` knows nothing about Qt and takes a file
name, so the work is simple: hand a list of names to a thread, and let each
file's answer come back across as a signal while the next one is already being
read.  A folder of packs, or one pack of a few hundred megabytes, is then
something the window watches happen rather than something it sits still for.

What arrives is the assets of one file at a time, not the whole run at the end:
the listing fills in as the files come in, which is what makes the bar in the
status line worth looking at, and what leaves something to show when a run is
stopped on the way.

Nothing here asks a person anything.  A file that cannot be read is reported by
signal and the run carries on with the next one, because one pack with a broken
tag is no reason to lose the nine beside it.
"""

from __future__ import annotations

from PyQt6.QtCore import QThread, pyqtSignal

from ..chump import ChumpError, read_assets

__all__ = ["OpenWorker"]


class OpenWorker(QThread):
    """Reads a list of packs one after another, away from the window's thread.

    :sig progressed: ``(done, total)`` after each file the run went through,
        read or refused, so the bar it drives always reaches its end.
    :sig file_read: one file's name, and the assets it holds.
    :sig file_refused: one file's name, and why it could not be read.
    :sig completed: how many files were read, how many were refused, and
        whether the run stopped before it was through the list.
    """

    progressed = pyqtSignal(int, int)
    file_read = pyqtSignal(str, object)
    file_refused = pyqtSignal(str, str)
    completed = pyqtSignal(int, int, bool)

    def __init__(self, paths: list[str]) -> None:
        super().__init__()
        self.paths = [str(path) for path in paths]
        self._stopping = False

    def run(self) -> None:  # QThread entry point
        total = len(self.paths)
        done = read = refused = 0
        for path in self.paths:
            if self._stopping:
                break
            try:
                assets = read_assets(path)
            except ChumpError as exc:
                refused += 1
                self.file_refused.emit(str(path), str(exc))
            else:
                read += 1
                self.file_read.emit(str(path), assets)
            done += 1
            self.progressed.emit(done, total)
        self.completed.emit(read, refused, done < total)

    def stop(self) -> None:
        """Ask the run to stop before the next file.

        Stopping is polite rather than immediate: a file being read is read to
        the end and put on the listing, and everything already on the listing
        stays there.  What is not started is what is not read.
        """
        self._stopping = True

"""Writing assets out as their own CDP files, away from the window.

Reading a pack and writing a dozen files out of it is the slow part of
extracting, and a window that stops drawing while it happens feels broken.  So
the work runs on a thread of its own: :class:`ExtractWorker` walks the assets
grouped by the file they came from - one read per pack, however many assets are
taken from it - and reports as it goes.

Nothing here touches a widget: the signals are the whole conversation, which is
why the command line can use :func:`extract_to` and print the same answers.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

from PyQt6.QtCore import QThread, pyqtSignal

from ..asset import Asset
from ..chump import ChumpError, SavePolicy, extract_assets, write_asset
from ..filenames import NameStyle, export_name

__all__ = ["ExtractWorker", "ExtractionReport", "extract_to"]


@dataclass
class ExtractionReport:
    """What an extraction did, in the numbers a status bar shows."""

    #: files written, whether under their own name or a numbered one
    saved: int = 0
    #: assets left alone because the file was already there
    skipped: int = 0
    #: what went wrong, one line per asset: ``(asset, message)``
    problems: list[tuple[Asset, str]] = field(default_factory=list)

    @property
    def summary(self) -> str:
        """One line saying what happened, for a status bar or a terminal."""
        parts = [f"{self.saved} saved"]
        if self.skipped:
            parts.append(f"{self.skipped} skipped")
        if self.problems:
            parts.append(f"{len(self.problems)} failed")
        return ", ".join(parts)


def extract_to(
    assets: list[Asset],
    directory: str | Path,
    style: NameStyle | None = None,
    policy: SavePolicy = SavePolicy.RENAME,
    progress=None,
    stop=None,
) -> ExtractionReport:
    """Write ``assets`` into ``directory`` as one CDP file each.

    :param progress: called as ``progress(done, total)`` after each asset.
    :param stop: called before each asset; when it says True the run ends early,
        with the assets already written left where they are.
    """
    style = style or NameStyle()
    report = ExtractionReport()
    where = Path(directory)

    # grouped by the pack they came from, so a pack is read once however many
    # assets are taken out of it
    by_source: "OrderedDict[Path, list[Asset]]" = OrderedDict()
    for asset in assets:
        by_source.setdefault(asset.source, []).append(asset)

    total = len(assets)
    done = 0
    for source, group in by_source.items():
        if stop and stop():
            break
        try:
            packed = extract_assets(source, group)
        except ChumpError as exc:
            for asset in group:
                report.problems.append((asset, str(exc)))
                done += 1
                if progress:
                    progress(done, total)
            continue

        for asset, data in packed:
            if stop and stop():
                break
            try:
                written = write_asset(data, export_name(asset, where, style), policy)
            except OSError as exc:
                report.problems.append((asset, f"{asset.kuid_text}: {exc}"))
                written = None
            if written is None:
                report.skipped += 1
            else:
                report.saved += 1
            done += 1
            if progress:
                progress(done, total)
    return report


class ExtractWorker(QThread):
    """Runs :func:`extract_to` off the window's thread.

    :sig progressed: ``(done, total)`` after each asset.
    :sig completed: the :class:`ExtractionReport` when the run is over, or
        ``None`` if it could not even start.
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
        policy: SavePolicy = SavePolicy.RENAME,
    ) -> None:
        super().__init__()
        self.assets = list(assets)
        self.directory = Path(directory)
        self.style = style or NameStyle()
        self.policy = policy
        self._stopping = False

    def run(self) -> None:  # QThread entry point
        try:
            report = extract_to(
                self.assets,
                self.directory,
                self.style,
                self.policy,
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

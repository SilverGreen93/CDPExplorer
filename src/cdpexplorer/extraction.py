"""Writing assets out as their own CDP files.

The same handful of steps every caller wants: group the assets by the pack they
came from - so a pack is read once however many assets are taken out of it -
name each one the way it was asked to be named, and write it, keeping or
replacing whatever was already there.

Asking a person about a file that is already there is not one of those steps:
a caller that can ask, asks first and hands the answers in as ``answers``, and a
caller that cannot - the command line - says what to do with its ``--on-existing``
switch.  Either way this is the same run of writes.

Nothing here knows about windows or terminals.  :func:`extract_to` reports
through two callables, ``progress`` for "how far along are you" and ``stop`` for
"are we still wanted", which is what lets the GUI drive it from a thread and the
command line drive it from a loop.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .asset import Asset
from .chump import ChumpError, SavePolicy, extract_assets, target_path, write_asset
from .filenames import NameStyle, export_name

__all__ = ["ExtractionReport", "extract_to"]


@dataclass
class ExtractionReport:
    """What an extraction did, in the numbers a status bar or a terminal shows."""

    #: files written, whether under their own name or a numbered one
    saved: int = 0
    #: assets not written: their file was already there and was left alone
    skipped: int = 0
    #: what went wrong, one line per asset: ``(asset, message)``
    problems: list[tuple[Asset, str]] = field(default_factory=list)
    #: the files that were written, in the order they were written
    written: list[Path] = field(default_factory=list)
    #: whether the run was stopped before it was through the assets it was given
    stopped: bool = False

    @property
    def summary(self) -> str:
        """One line saying what happened."""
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
    answers: dict[Path, SavePolicy] | None = None,
    progress: Callable[[int, int], None] | None = None,
    stop: Callable[[], bool] | None = None,
) -> ExtractionReport:
    """Write ``assets`` into ``directory`` as one CDP file each.

    :param style: how to name the files; the default is the kuid alone.
    :param policy: what to do when a file of that name is already there and
        nobody has been asked about it.
    :param answers: what a person said about the files that were already there,
        as ``{file: SavePolicy.OVERWRITE}`` for the ones to replace and
        ``SavePolicy.SKIP`` for the ones to leave alone.  Those files are named
        as :func:`cdpexplorer.chump.target_path` names them.  An answer is spent
        on the asset it was asked for: a second asset after it that wants the
        same name falls back to ``policy``, which keeps both files.
    :param progress: called as ``progress(done, total)`` after each asset.
    :param stop: called before each asset; when it says True the run ends early,
        with the files already written left where they are.  The report says so
        in :attr:`ExtractionReport.stopped`.
    """
    style = style or NameStyle()
    report = ExtractionReport()
    where = Path(directory)
    asked = dict(answers or {})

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
            base = export_name(asset, where, style)
            # an answer is spent on the asset it was given for: a second asset
            # wanting the same name is a question nobody has answered yet, and
            # the safe answer to that one is to keep both files
            chosen = asked.pop(target_path(base), policy)
            try:
                written = write_asset(data, base, chosen)
            except OSError as exc:
                report.problems.append((asset, f"{asset.kuid_text}: {exc}"))
                written = None
            if written is None:
                report.skipped += 1
            else:
                report.saved += 1
                report.written.append(written)
            done += 1
            if progress:
                progress(done, total)
    # a run that was asked to stop and still had assets in front of it is a
    # stopped run; one that was asked after the last asset wrote everything
    report.stopped = done < total and bool(stop and stop())
    return report

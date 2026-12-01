"""The listings a person can take away: a CSV file, a kuid list, an asset list.

These are the same rows the window shows, written out as text, so the window
and the command line agree on what a listing of a CDP file says.  The CSV is
quoted the way CSV wants - a description with a comma in it survives - and
ends its lines with CR LF, which is what every spreadsheet on Windows expects.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from .asset import COLUMNS, GRID_COLUMNS, Asset

__all__ = [
    "asset_line",
    "asset_list_text",
    "csv_rows_text",
    "csv_text",
    "detail_rows_text",
    "kuid_list_text",
    "write_listing",
]


def csv_text(assets: list[Asset]) -> str:
    """The listing as CSV text, header row first."""
    return _rows(assets, header=True, columns=COLUMNS)


def csv_rows_text(assets: list[Asset], header: bool = False) -> str:
    """The assets as CSV rows in the grid's columns, so a paste lines up.

    The grid shows no Filename column, and neither does this.  A listing of
    "asset details" decides that column for itself: :func:`detail_rows_text`.
    """
    return _rows(assets, header=header, columns=GRID_COLUMNS)


def detail_rows_text(assets: list[Asset], header: bool) -> str:
    """The assets as CSV rows, with the Filename column when packs are mixed.

    This is what the window's "Asset details" copies and saves.  Rows that all
    came from one pack need the grid's eight columns and no more - a ninth
    saying which pack they came from would say the same thing on every line -
    while rows spread over more than one pack do need it, because there the
    question it answers has more than one answer.

    ``header`` writes the column names above the rows, which a saved file wants
    and a clipboard paste next to the grid does not.
    """
    mixed = len({asset.source for asset in assets}) > 1
    return _rows(assets, header=header, columns=COLUMNS if mixed else GRID_COLUMNS)


def _rows(assets: list[Asset], header: bool, columns: tuple[str, ...]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    if header:
        writer.writerow(columns)
    grid = columns is GRID_COLUMNS
    for asset in assets:
        writer.writerow(asset.grid_row() if grid else asset.row())
    return buffer.getvalue()


def write_listing(path: str | Path, text: str) -> Path:
    """Write ``text`` to ``path`` exactly as it is, and return that path.

    Written with the line endings the text already has rather than whatever the
    platform prefers: a CSV of this program's is CRLF through, because that is
    what a spreadsheet on Windows expects and what the old tool wrote.
    """
    target = Path(path)
    if str(target.parent) not in ("", "."):
        target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text)
    return target


def kuid_list_text(assets: list[Asset], separator: str = ",") -> str:
    """The kuids of every asset, one after another: ``<kuid:1:2>,<kuid:3:4>``.

    No separator after the last one, and no line at the end: this is what goes
    on the clipboard, and what a kuid list file holds.
    """
    return separator.join(asset.kuid_text for asset in assets)


def asset_line(asset: Asset) -> str:
    """One asset on one line: its kuid, then the name a person calls it by."""
    return f"{asset.kuid_text} {asset.username}"


def asset_list_text(assets: list[Asset], end: str = "\n") -> str:
    """One line per asset: its kuid, then the name a person would call it by.

    ``end`` is what ends each line: a file written by the command line ends
    with ``\\n``, while the clipboard is given whatever this system writes.
    """
    return "".join(f"{asset_line(asset)}{end}" for asset in assets)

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

from .asset import COLUMNS, Asset

__all__ = ["asset_list_text", "csv_text", "kuid_list_text", "write_csv"]


def csv_text(assets: list[Asset]) -> str:
    """The listing as CSV text, header row first."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(COLUMNS)
    for asset in assets:
        writer.writerow(asset.row())
    return buffer.getvalue()


def write_csv(path: str | Path, assets: list[Asset]) -> Path:
    """Write the listing to ``path`` as a CSV file, and return that path."""
    target = Path(path)
    if target.parent != Path(""):
        target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="") as handle:
        handle.write(csv_text(assets))
    return target


def kuid_list_text(assets: list[Asset], separator: str = ",") -> str:
    """The kuids of every asset, one after another: ``<kuid:1:2>,<kuid:3:4>``.

    No separator after the last one, and no line at the end: this is what goes
    on the clipboard, and what a kuid list file holds.
    """
    return separator.join(asset.kuid_text for asset in assets)


def asset_list_text(assets: list[Asset]) -> str:
    """One line per asset: its kuid, then the name a person would call it by."""
    return "".join(f"{asset.kuid_text} {asset.username}\n" for asset in assets)

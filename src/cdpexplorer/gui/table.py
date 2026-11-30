"""The listing: one row per asset, sorted and searchable.

The table only ever shows what :func:`cdpexplorer.chump.read_assets` returned,
in the order it returned them unless the person has clicked a column header.
Row order is therefore not something to trust, so every row carries the number
of its asset in the list it came from: :meth:`asset_at` and
:meth:`selected_assets` go by that number rather than by the row on screen, and
a sort cannot mix an extract up with the wrong asset.

Rows that a search does not match are hidden rather than removed, so the
listing stays as it was and clearing the search shows everything again.
"""

from __future__ import annotations

from typing import Iterable

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QAbstractItemView, QTableWidget, QTableWidgetItem, QHeaderView

from ..asset import COLUMNS, Asset
from ..export import asset_list_text, kuid_list_text

__all__ = ["AssetTable"]

#: what each row remembers about where it came from
_ASSET_INDEX = Qt.ItemDataRole.UserRole


class _NameItem(QTableWidgetItem):
    """A cell that sorts as text and never as a number.

    A build column is text on screen but reads as a number to Qt's default
    sort, so ``1.10`` lands before ``1.9``.  Everything here sorts as the text
    a person reads, which is what the old tool did too.
    """

    def __lt__(self, other: QTableWidgetItem) -> bool:  # type: ignore[override]
        return self.text().casefold() < other.text().casefold()


class AssetTable(QTableWidget):
    """The table of assets, with the selection and searching a listing needs."""

    def __init__(self) -> None:
        super().__init__(0, len(COLUMNS))
        self.setHorizontalHeaderLabels(COLUMNS)
        self.verticalHeader().setVisible(False)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSortingEnabled(True)
        # Qt starts with an arrow on the first column pointing down, and turning
        # sorting on sorts by it: a file's assets would arrive backwards before
        # anybody had clicked anything.  No column is sorted until a header is
        # clicked, which is when the order stops being the file's.
        self.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.setAlternatingRowColors(True)
        self.horizontalHeader().setStretchLastSection(True)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        #: every asset on screen, in the order the files listed them
        self.assets: list[Asset] = []
        #: what is being searched for, empty when nothing is
        self.filter_text = ""

    # ------------------------------------------------------------------
    # filling it in
    # ------------------------------------------------------------------
    def set_assets(self, assets: list[Asset]) -> None:
        """Show exactly ``assets``, replacing whatever was on screen."""
        self.assets = list(assets)
        self._rebuild()

    def add_assets(self, assets: Iterable[Asset]) -> None:
        """Add more assets below the ones already on screen."""
        self.assets.extend(assets)
        self._rebuild()

    def clear_assets(self) -> None:
        """Empty the listing."""
        self.assets = []
        self.filter_text = ""
        self._rebuild()

    def _rebuild(self) -> None:
        """Put the rows back from :attr:`assets`, keeping the current search."""
        self.setSortingEnabled(False)
        self.setRowCount(len(self.assets))
        for row, asset in enumerate(self.assets):
            for column, value in enumerate(asset.row()):
                item = _NameItem(value)
                item.setData(_ASSET_INDEX, row)
                if column:
                    item.setToolTip(value)
                self.setItem(row, column, item)
        self.setSortingEnabled(True)
        self.apply_filter(self.filter_text)

    # ------------------------------------------------------------------
    # what is selected
    # ------------------------------------------------------------------
    def asset_at(self, row: int) -> Asset | None:
        """The asset a row shows, or None for a row that does not show one."""
        item = self.item(row, 0)
        if item is None:
            return None
        return self.assets[item.data(_ASSET_INDEX)]

    def current_asset(self) -> Asset | None:
        """The asset on the current row, or None when nothing is selected."""
        return self.asset_at(self.currentRow())

    def selected_assets(self) -> list[Asset]:
        """Every asset with a selected row, in the order the files listed them."""
        indexes = self.selectionModel().selectedRows()
        rows = set()
        for index in indexes:
            item = self.item(index.row(), 0)
            if item is not None:
                rows.add(item.data(_ASSET_INDEX))
        return [asset for index, asset in enumerate(self.assets) if index in rows]

    # ------------------------------------------------------------------
    # searching
    # ------------------------------------------------------------------
    def set_filter(self, text: str) -> int:
        """Show only the rows matching ``text``; returns how many do."""
        self.filter_text = text
        self.apply_filter(text)
        return sum(1 for row in range(self.rowCount()) if not self.isRowHidden(row))

    def apply_filter(self, text: str) -> None:
        """Hide the rows ``text`` does not match; empty text shows them all."""
        needle = text.casefold()
        for row in range(self.rowCount()):
            if not needle:
                self.setRowHidden(row, False)
                continue
            shown = any(
                (self.item(row, column) or QTableWidgetItem()).text().casefold().find(needle) >= 0
                for column in range(self.columnCount())
            )
            self.setRowHidden(row, not shown)

    def find_row(self, text: str, *, case_sensitive: bool = False, after: int = -1) -> int:
        """The next row after ``after`` holding ``text``, or -1 when none does.

        Hidden rows are searched too, so a search that matches something the
        filter has tucked away still reports it; the caller decides whether to
        show it.
        """
        if not text:
            return -1
        for offset in range(1, self.rowCount() + 1):
            row = (after + offset) % self.rowCount() if self.rowCount() else -1
            if row < 0:
                return -1
            for column in range(self.columnCount()):
                item = self.item(row, column)
                if item is None:
                    continue
                haystack, needle = item.text(), text
                if not case_sensitive:
                    haystack, needle = haystack.casefold(), needle.casefold()
                if needle in haystack:
                    return row
        return -1

    # ------------------------------------------------------------------
    # the clipboard
    # ------------------------------------------------------------------
    def kuid_list(self, assets: list[Asset] | None = None) -> str:
        """The kuids on screen - or of ``assets`` - as one comma-separated run."""
        return kuid_list_text(assets if assets is not None else self.assets)

    def asset_list(self, assets: list[Asset] | None = None) -> str:
        """One line per asset: its kuid, then the name a person calls it by."""
        return asset_list_text(assets if assets is not None else self.assets)

    def asset_info(self, asset: Asset) -> str:
        """One asset's details as lines a person can paste anywhere.

        Labels rather than a CSV row, because this goes into a forum post or a
        note, where ``<kuid:1:2>,Untitled,vehicle,,1.3`` reads as noise.
        """
        return "\n".join(
            f"{label}: {value}"
            for label, value in (
                ("KUID", asset.kuid_text),
                ("Username", asset.username),
                ("Kind", asset.kind),
                ("Class", asset.category_class),
                ("Build", asset.trainz_build_text),
                ("Region", asset.category_region),
                ("Era", asset.category_era),
                ("Description", asset.description),
                ("Filename", str(asset.source)),
            )
        )

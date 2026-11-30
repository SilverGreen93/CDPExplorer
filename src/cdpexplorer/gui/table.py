"""The listing: one row per asset, sorted and searchable.

The table only ever shows what :func:`cdpexplorer.chump.read_assets` returned,
in the order it returned them unless the person has clicked a column header.
Row order is therefore not something to trust, so every row carries the number
of its asset in the list it came from: :meth:`asset_at` and
:meth:`selected_assets` go by that number rather than by the row on screen, and
a sort cannot mix an extract up with the wrong asset.

Searching walks a selection over the rows - :meth:`find_row` and
:meth:`previous_row` - rather than hiding the ones that do not match, so the
listing stays exactly as it was and the keys only move what is already on
screen.
"""

from __future__ import annotations

from typing import Iterable

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QAbstractItemView, QTableWidget, QTableWidgetItem, QHeaderView

from ..asset import COLUMNS, Asset
from ..export import asset_list_text, kuid_list_text
from ..search import row_matches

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
        self._rebuild()

    def _rebuild(self) -> None:
        """Put the rows back from :attr:`assets`."""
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
    def _says(self, row: int, text: str, match_case: bool, whole_word: bool) -> bool:
        """Whether any cell of ``row`` says ``text``."""
        values = [
            (self.item(row, column) or QTableWidgetItem()).text()
            for column in range(self.columnCount())
        ]
        return row_matches(values, text, match_case=match_case, whole_word=whole_word)

    def find_row(
        self,
        text: str,
        *,
        match_case: bool = False,
        whole_word: bool = False,
        after: int = -1,
    ) -> int:
        """The next row after ``after`` saying ``text``, or -1 when none does.

        A search that finds nothing past that point starts again at the top of
        the listing, which is what pressing the same key over and over comes to
        mean: the rows are gone round in a ring, and the bottom is not a wall.
        """
        if not text or not self.rowCount():
            return -1
        for offset in range(1, self.rowCount() + 1):
            row = (after + offset) % self.rowCount()
            if self._says(row, text, match_case, whole_word):
                return row
        return -1

    def previous_row(
        self,
        text: str,
        *,
        match_case: bool = False,
        whole_word: bool = False,
        before: int = -1,
    ) -> int:
        """The last row before ``before`` saying ``text``, or -1 when none does.

        The same ring as :meth:`find_row`, gone round the other way: a search
        that finds nothing before that point takes the last row of the listing,
        so the key can be pressed again and again without stopping at the top.
        Nothing selected (``before`` of -1) starts from the very bottom.
        """
        if not text or not self.rowCount():
            return -1
        start = before if before >= 0 else self.rowCount()
        for offset in range(1, self.rowCount() + 1):
            row = (start - offset) % self.rowCount()
            if self._says(row, text, match_case, whole_word):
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

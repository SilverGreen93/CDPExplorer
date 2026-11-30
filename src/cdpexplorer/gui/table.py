"""The listing: one row per asset, sorted and filtered.

The table only ever shows what :func:`cdpexplorer.chump.read_assets` returned,
in the order it returned them unless the person has clicked a column header.
Row order is therefore not something to trust, so every row carries the number
of its asset in the list it came from: :meth:`asset_at` and
:meth:`selected_assets` go by that number rather than by the row on screen, and
a sort cannot mix an extract up with the wrong asset.

It shows :data:`cdpexplorer.asset.GRID_COLUMNS`, which is the listing without
the Filename column: the file tree down the left of the window says which pack
a row came from, and a CSV keeps the column because a saved file has no tree
beside it.

Two filters, anded. The box above the table (:mod:`.filter`) matches text in
the columns; :meth:`set_file_filter` shows one pack's assets because something
in the tree (:mod:`.tree`) was picked. Both hide rows rather than removing
them, and both are remembered, so the listing stays as it was and clearing a
filter shows everything again.
"""

from __future__ import annotations

from typing import Iterable

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QAbstractItemView, QTableWidget, QTableWidgetItem, QHeaderView

from ..asset import (
    GRID_COLUMNS,
    Asset,
    COL_BUILD,
    COL_CLASS,
    COL_KIND,
    COL_KUID,
    COL_REGION,
    COL_USERNAME,
)
from ..export import asset_list_text, kuid_list_text

__all__ = ["AssetTable"]

#: what each row remembers about where it came from
_ASSET_INDEX = Qt.ItemDataRole.UserRole


#: the extra width the auto-fit columns ask for beyond their text
#:
#: ``ResizeToContents`` sizes a column to the delegate's own size hint, but
#: the delegate then draws with wider margins than that hint counted on, and
#: at fractional DPI scaling (125% and up) the text lands a pixel or two past
#: the room left and gets cut with "...".  A few spare pixels on each auto-fit
#: column keep the whole text on screen.
_FIT_SLACK = 16

#: which columns take that slack: the ones in ``ResizeToContents`` mode
_AUTO_FIT = (COL_KUID, COL_USERNAME, COL_KIND, COL_CLASS, COL_BUILD, COL_REGION)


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
        super().__init__(0, len(GRID_COLUMNS))
        self.setHorizontalHeaderLabels(GRID_COLUMNS)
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
        # everything is draggable, except the short columns, which snap to the
        # widest text they hold and keep that width as the listing changes
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for column in _AUTO_FIT:
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        #: every asset on screen, in the order the files listed them
        self.assets: list[Asset] = []
        #: what the box above the table is filtering by, empty when it is empty
        self.filter_text = ""
        #: which column that filter looks in, None for every column at once
        self.filter_column: int | None = None
        #: the one file whose assets are shown, empty for every opened file
        self.file_filter = ""

    def sizeHintForColumn(self, column: int) -> int:
        """The width an auto-fit column asks the header for.

        Qt's own hint is the text plus its own margins, which the delegate's
        drawing does not quite leave room for once the display scales past
        100% - the text lands a pixel over the line and comes back "...".
        The auto-fit columns ask for :data:`_FIT_SLACK` more; the draggable
        ones keep Qt's answer.
        """
        hint = super().sizeHintForColumn(column)
        if hint >= 0 and column in _AUTO_FIT:
            return hint + _FIT_SLACK
        return hint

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
        self.file_filter = ""  # the file it narrowed to is gone with them
        self._rebuild()

    def _rebuild(self) -> None:
        """Put the rows back from :attr:`assets`, keeping the current filter."""
        self.setSortingEnabled(False)
        self.setRowCount(len(self.assets))
        for row, asset in enumerate(self.assets):
            for column, value in enumerate(asset.grid_row()):
                item = _NameItem(value)
                item.setData(_ASSET_INDEX, row)
                if column:
                    item.setToolTip(value)
                self.setItem(row, column, item)
        self.setSortingEnabled(True)
        self.apply_filter()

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
        """Every asset with a selected row, in the order the rows are shown.

        The order of the rows is what a person looked at and dragged across,
        so it is the order a copied or saved list comes back in - not the order
        the packs happened to list their assets.
        """
        rows = set()
        for index in self.selectionModel().selectedRows():
            if self.item(index.row(), 0) is not None:
                rows.add(index.row())
        chosen: list[Asset] = []
        for row in range(self.rowCount()):
            if row not in rows:
                continue
            asset = self.asset_at(row)
            if asset is not None:
                chosen.append(asset)
        return chosen

    # ------------------------------------------------------------------
    # filtering
    # ------------------------------------------------------------------
    def select_asset(self, kuid_text: str) -> bool:
        """Put the selection on the row whose kuid is ``kuid_text``.

        A row the filter has tucked away is shown again first, so a pick in
        the file tree always lands where the eyes can see it.
        """
        for row in range(self.rowCount()):
            item = self.item(row, COL_KUID)
            if item is not None and item.text() == kuid_text:
                self.setRowHidden(row, False)
                self.selectRow(row)
                self.scrollToItem(item)
                return True
        return False

    def row_for_kuid(self, kuid_text: str) -> int:
        """The row whose kuid is ``kuid_text``, or -1 when none is.

        The row is not shown or selected: this only says where it is, which is
        what a right click in the file tree asks - which asset does this
        branch stand for?
        """
        for row in range(self.rowCount()):
            item = self.item(row, COL_KUID)
            if item is not None and item.text() == kuid_text:
                return row
        return -1

    def sources(self) -> list[str]:
        """Which files the rows came from, in the order the listing shows them.

        Every file is named once, however many rows came out of it, because
        the question this answers is "how many packs are on screen?".
        """
        seen: list[str] = []
        for asset in self.assets:
            source = str(asset.source)
            if source not in seen:
                seen.append(source)
        return seen

    def set_filter(self, text: str, column: int | None = None) -> int:
        """Show only the rows saying ``text``; returns how many do.

        ``column`` is the one column to look in, or None to look in every
        column at once.  The table remembers both, so a sort or a newly
        opened file leaves the listing filtered exactly as it was.
        """
        self.filter_text = text
        self.filter_column = column
        self.apply_filter()
        return sum(1 for row in range(self.rowCount()) if not self.isRowHidden(row))

    def set_file_filter(self, source: str) -> int:
        """Show only the assets read out of one file; empty means all of them.

        This is the half of the filtering the tree on the left decides: pick
        a file - or anything under it, a kuid, a folder, one texture - and
        the listing narrows to that pack; pick "All opened files" and the
        whole listing is back.  It is remembered like the text filter, so a
        sort or a rebuild keeps the listing narrowed to the same file.
        """
        self.file_filter = source
        self.apply_filter()
        return sum(1 for row in range(self.rowCount()) if not self.isRowHidden(row))

    def apply_filter(self) -> None:
        """Hide the rows the two filters do not both agree on.

        A row is on screen when it came from the file the tree picked, and
        when its text says what the box above the listing holds: the two
        filters are anded, because a pick in the tree says which pack and
        the box says what inside it.
        """
        needle = self.filter_text.casefold()
        columns = (
            range(self.columnCount())
            if self.filter_column is None or not 0 <= self.filter_column < self.columnCount()
            else [self.filter_column]
        )
        for row in range(self.rowCount()):
            if not self._from_the_picked_file(row):
                self.setRowHidden(row, True)
                continue
            if not needle:
                self.setRowHidden(row, False)
                continue
            shown = any(
                needle in (self.item(row, column) or QTableWidgetItem()).text().casefold()
                for column in columns
            )
            self.setRowHidden(row, not shown)

    def _from_the_picked_file(self, row: int) -> bool:
        """Whether a row belongs to the file the tree has narrowed to."""
        if not self.file_filter:
            return True
        asset = self.asset_at(row)
        return asset is not None and str(asset.source) == self.file_filter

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

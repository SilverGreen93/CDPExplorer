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
the columns, shows one exact value when a Statistics bar was double-clicked, or
shows the rows that come more than once - a kuid two assets use, one kind of
kuid met in two versions, or one kuid whose copies describe the asset
differently.  :meth:`set_file_filter` shows one pack's assets
because something in the tree (:mod:`.tree`) was picked.  Both hide rows rather
than removing them, and both are remembered, so the listing stays as it was and
clearing a filter shows everything again.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Callable, Iterable, Mapping

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QAbstractItemView, QTableWidget, QTableWidgetItem, QHeaderView

from ..asset import (
    GRID_COLUMNS,
    Asset,
    COL_AUTHOR,
    COL_BUILD,
    COL_CLASS,
    COL_KIND,
    COL_KUID,
    COL_USERNAME,
)
from ..export import asset_list_text, kuid_list_text

__all__ = ["AssetTable"]

#: what each row remembers about where it came from
_ASSET_INDEX = Qt.ItemDataRole.UserRole


#: the extra width the snapping columns ask for beyond their text
#:
#: Qt sizes a column to the delegate's own size hint, but the delegate then
#: draws with wider margins than that hint counted on, and at fractional DPI
#: scaling (125% and up) the text lands a pixel or two past the room left and
#: gets cut with "...".  A few spare pixels on each column that snaps keep the
#: whole text on screen.
_FIT_SLACK = 16

#: which columns take that slack, and which :meth:`AssetTable.snap_columns`
#: sizes to their text as the listing is filled in.  Era and Region are not in
#: here: what those two hold is a short word at most, and one long answer in a
#: big listing should not push the columns after it off the screen, so they keep
#: the width the header starts with until somebody drags them.
_AUTO_FIT = (COL_KUID, COL_USERNAME, COL_AUTHOR, COL_KIND, COL_CLASS, COL_BUILD)

#: what the views that look for assets coming more than once treat as the same
#: asset twice over: the exact kuid, or its class, which is that kuid with the
#: version taken off - so `<kuid:333:444:127>` and `<kuid2:333:444:6>` are one
#: asset met in two versions.  The third view groups by the exact kuid and then
#: asks whether the copies say different things about themselves
DUPLICATE_BY_KUID = "kuid"
DUPLICATE_BY_VERSIONS = "versions"
DUPLICATE_BY_CONFLICT = "conflict"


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
        # every column can be dragged to a new width; the short ones are first
        # sized to the text they hold, which is done when the listing is filled
        # in - see :meth:`snap_columns`
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        #: every asset on screen, in the order the files listed them
        self.assets: list[Asset] = []
        #: what the box above the table is filtering by, empty when it is empty
        self.filter_text = ""
        #: which column that filter looks in, None for every column at once
        self.filter_column: int | None = None
        #: an exact test set by a Statistics bar, when one was double-clicked
        self.asset_filter: Callable[[Asset], bool] | None = None
        #: True while only the assets that come more than once are shown
        self.duplicate_filter = False
        #: which "more than once" that is: the same kuid, or one class of kuid
        #: in more than one version
        self.duplicate_by = DUPLICATE_BY_KUID
        #: the one file whose assets are shown, empty for every opened file
        self.file_filter = ""

    def sizeHintForColumn(self, column: int) -> int:
        """The width a snapping column asks for when it is sized to its text.

        Qt's own hint is the text plus its own margins, which the delegate's
        drawing does not quite leave room for once the display scales past
        100% - the text lands a pixel over the line and comes back "...".
        The columns that snap ask for :data:`_FIT_SLACK` more; the ones that
        only get a width from a drag keep Qt's answer.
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
        """Add more assets below the ones already on screen.

        Only the rows the new assets need are made, and only those rows are
        looked at by the filters: the rows already on screen keep the items they
        have and the visibility they were given.  Opening a fifth pack is then
        the work of the fifth pack, not of the five packs together, which is
        what keeps a folder full of packs from taking longer and longer each time.

        The columns are sized to the whole listing again, so a width somebody
        dragged to makes way for the text the new pack brought.
        """
        first = len(self.assets)
        self.assets.extend(assets)
        self.setSortingEnabled(False)
        self.setRowCount(len(self.assets))
        for row in range(first, len(self.assets)):
            self._fill_row(row)
        self.setSortingEnabled(True)
        self.snap_columns()
        if self.duplicate_filter:
            # the new assets can make an old row a duplicate too, so the
            # whole listing is asked again rather than only the new rows
            self.apply_filter()
        else:
            self._hide_rows(first)

    def clear_assets(self) -> None:
        """Empty the listing."""
        self.assets = []
        self.file_filter = ""  # the file it narrowed to is gone with them
        self._rebuild()

    def _rebuild(self) -> None:
        """Put the rows back from :attr:`assets`, keeping the current filter."""
        self.setSortingEnabled(False)
        self.setRowCount(len(self.assets))
        for row in range(len(self.assets)):
            self._fill_row(row)
        self.setSortingEnabled(True)
        self.snap_columns()
        self.apply_filter()

    def _fill_row(self, row: int) -> None:
        """The cells of one row, and the row's number in :attr:`assets`."""
        for column, value in enumerate(self.assets[row].grid_row()):
            item = _NameItem(value)
            item.setData(_ASSET_INDEX, row)
            if column:
                item.setToolTip(value)
            self.setItem(row, column, item)

    def snap_columns(self, columns: Iterable[int] = _AUTO_FIT) -> None:
        """Size ``columns`` to the text they hold, then leave them alone.

        The listing works out its own widths as it is filled in, which is the
        moment the text - and so the widths - are known.  Afterwards every
        column is draggable and keeps whatever width it is given: only the next
        listing that arrives, or an Author cell that turns into a name, moves
        one again.

        Qt measures the rows that are on screen, so the rows a filter has
        tucked away are shown for the measuring and tucked back afterwards:
        a listing narrowed to one pack should not cut off the longer text of
        the packs that are still open.
        """
        if not self.assets:
            return  # nothing to measure, so keep the widths they have
        hidden = [row for row in range(self.rowCount()) if self.isRowHidden(row)]
        self.setUpdatesEnabled(False)
        for row in hidden:
            self.setRowHidden(row, False)
        for column in columns:
            self.resizeColumnToContents(column)
        for row in hidden:
            self.setRowHidden(row, True)
        self.setUpdatesEnabled(True)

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
    # who made what
    # ------------------------------------------------------------------
    def set_author_names(self, names: Mapping[int, str]) -> int:
        """Say which account the assets with those author ids belong to.

        Only the display changes: the asset keeps its number and gains a name, so
        a row that has been on screen all along keeps its selection and its place
        in the sort while its Author cell fills in.  Returns how many assets
        learned something, which is how the window says what a lookup did.
        """
        changed = 0
        for asset in self.assets:
            name = names.get(asset.kuid.user_id)
            if name and asset.author_name != name:
                asset.author_name = name
                changed += 1
        if changed:
            self._paint_authors()
        return changed

    def forget_author_names(self) -> int:
        """Every Author cell back to the number it was read as."""
        changed = sum(1 for asset in self.assets if asset.author_name)
        for asset in self.assets:
            asset.author_name = ""
        if changed:
            self._paint_authors()
        return changed

    def _paint_authors(self) -> None:
        """The Author cell of every row, from the asset that row shows.

        Row order is whatever a header click made of it, so the asset behind a row
        is the number its first cell remembers rather than the row's own number.
        A filter that reads the listing's text is applied again afterwards: the
        text it matched was a number, and a name is a different answer.  Before
        that filter runs the Author column is sized to what it now holds, since
        a name is usually longer than the number it took the place of.
        """
        for row in range(self.rowCount()):
            anchor = self.item(row, COL_KUID)
            cell = self.item(row, COL_AUTHOR)
            if anchor is None or cell is None:
                continue
            asset = self.assets[anchor.data(_ASSET_INDEX)]
            cell.setText(asset.author_text)
            cell.setToolTip(asset.author_text)
        self.snap_columns((COL_AUTHOR,))
        if self.filter_text:
            self.apply_filter()

    # ------------------------------------------------------------------
    # filtering
    # ------------------------------------------------------------------
    def select_asset(self, kuid_text: str, source: str | None = None) -> bool:
        """Put the selection on the row whose kuid is ``kuid_text``.

        A row the filter has tucked away is shown again first, so a pick in
        the file tree always lands where the eyes can see it.

        ``source`` is the file the pick stood under.  Two open packs can hold
        the same kuid, and then the kuid alone does not say which row is meant:
        a click inside one file's branch means that file's asset, and the other
        copy stays tucked away rather than being pulled back on screen.
        """
        row = self.row_for_kuid(kuid_text, source)
        if row < 0:
            return False
        self.setRowHidden(row, False)
        self.selectRow(row)
        self.scrollToItem(self.item(row, COL_KUID))
        return True

    def row_for_kuid(self, kuid_text: str, source: str | None = None) -> int:
        """The row whose kuid is ``kuid_text``, or -1 when none is.

        The row is not shown or selected: this only says where it is, which is
        what a right click in the file tree asks - which asset does this
        branch stand for?

        ``source`` asks for the asset of one file, which is the answer when the
        same kuid is open twice over: the branch that was clicked on hangs under
        one of the two files, and that is the asset it stands for.
        """
        for row in range(self.rowCount()):
            item = self.item(row, COL_KUID)
            if item is None or item.text() != kuid_text:
                continue
            if source and str(self.assets[item.data(_ASSET_INDEX)].source) != source:
                continue
            return row
        return -1

    def set_filter(
        self,
        text: str,
        column: int | None = None,
        *,
        asset_filter: Callable[[Asset], bool] | None = None,
    ) -> int:
        """Show only the rows saying ``text``; returns how many do.

        ``column`` is the one column to look in, or None to look in every
        column at once.  ``asset_filter`` is an exact test instead of a text
        match, which is how a double-clicked Statistics bar asks for the assets
        behind it.  The table remembers both, so a sort or a newly opened file
        leaves the listing filtered exactly as it was.  An ordinary text filter
        also puts away a duplicate view: the box and the duplicate command use
        the same filter, so only one of them can be showing.
        """
        self.filter_text = text
        self.filter_column = column
        self.asset_filter = asset_filter
        self.duplicate_filter = False
        self.apply_filter()
        return sum(1 for row in range(self.rowCount()) if not self.isRowHidden(row))

    def set_duplicate_filter(self, by: str = DUPLICATE_BY_KUID) -> int:
        """Show the assets that come more than once; returns how many do.

        ``by`` says what counts as the same asset twice over:
        :data:`DUPLICATE_BY_KUID` is one kuid two assets use,
        :data:`DUPLICATE_BY_VERSIONS` is one class of kuid - the same asset with
        its version taken off - met in two different versions, and
        :data:`DUPLICATE_BY_CONFLICT` is one kuid whose copies describe
        themselves differently.  The count is taken over the whole listing, not
        just the rows a pick in the tree left on show, so a pair is still found
        when one of its files is hidden.
        """
        self.filter_text = ""
        self.filter_column = COL_KUID
        self.asset_filter = None
        self.duplicate_filter = True
        self.duplicate_by = by
        self.apply_filter()
        return sum(1 for row in range(self.rowCount()) if not self.isRowHidden(row))

    def sort_by_kuid(self) -> None:
        """Put the listing in KUID order, then put the filters back.

        Qt's sort moves the rows around; their hidden states need the current
        filter asked again so a narrowed listing stays narrowed to the same
        assets after the sort.
        """
        self.sortItems(COL_KUID, Qt.SortOrder.AscendingOrder)
        self.horizontalHeader().setSortIndicator(COL_KUID, Qt.SortOrder.AscendingOrder)
        self.apply_filter()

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
        """Hide the rows the two filters do not both agree on."""
        self._hide_rows(0)

    def _hide_rows(self, first: int) -> None:
        """The same, from ``first`` down: the rows above it were settled already.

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
        # one count for the whole listing, however many rows are being asked
        wanted = self._duplicate_keys() if self.duplicate_filter else None
        for row in range(first, self.rowCount()):
            if not self._from_the_picked_file(row):
                self.setRowHidden(row, True)
                continue
            if wanted is not None:
                asset = self.asset_at(row)
                self.setRowHidden(
                    row, asset is None or self._duplicate_key(asset) not in wanted
                )
                continue
            if self.asset_filter is not None:
                asset = self.asset_at(row)
                self.setRowHidden(
                    row, asset is None or not self.asset_filter(asset)
                )
                continue
            if not needle:
                self.setRowHidden(row, False)
                continue
            shown = any(
                needle in (self.item(row, column) or QTableWidgetItem()).text().casefold()
                for column in columns
            )
            self.setRowHidden(row, not shown)

    def _duplicate_key(self, asset: Asset) -> object:
        """What the view in force groups an asset under.

        The exact kuid for two views; its class for the versions view, which is
        the same asset once its version number is taken off - so `<kuid:123:1234>`
        beside `<kuid2:123:1234:2>` is one asset, and `<kuid2:333:444:6>` beside
        `<kuid:333:444:127>` is another.
        """
        if self.duplicate_by == DUPLICATE_BY_VERSIONS:
            return asset.kuid.as_class_string()
        return asset.kuid

    def _duplicate_keys(self) -> set:
        """The groups the view in force keeps.

        Counted over every asset, so two copies in two files count whatever the
        tree is showing, and the two kinds of kuid that read back as the same
        class count together.  Versions are only worth showing when the numbers
        differ - two rows of one version are that asset once over - and a kuid
        is only a conflict when its copies describe themselves differently.
        """
        if self.duplicate_by == DUPLICATE_BY_VERSIONS:
            versions: dict[object, set[int]] = defaultdict(set)
            for asset in self.assets:
                versions[self._duplicate_key(asset)].add(asset.kuid.version)
            return {
                class_id
                for class_id, numbers in versions.items()
                if len(numbers) > 1
            }
        if self.duplicate_by == DUPLICATE_BY_CONFLICT:
            said: dict[object, set[tuple[str, ...]]] = defaultdict(set)
            for asset in self.assets:
                said[self._duplicate_key(asset)].add(asset.what_it_says())
            return {kuid for kuid, descriptions in said.items() if len(descriptions) > 1}
        counted = Counter(self._duplicate_key(asset) for asset in self.assets)
        return {key for key, times in counted.items() if times > 1}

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

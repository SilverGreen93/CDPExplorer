"""The row above the listing: a filter box and the column it applies to.

Typing filters the table straight away - the rows that do not say the text
tuck themselves out of sight and come back the moment the text changes - so
the box holds what the listing is showing, not a search someone has to
re-run.  The X inside the box empties it, and with it the filter.

The box is called "Filter content:" because it reads the assets, while the
tree's own "Filter files:" box next to it reads the opened files and what
each asset holds.

"Apply on" narrows the filter from every column to the one the person picks,
so a kind, a region or a build can be isolated without writing a pattern.
A double-clicked Statistics bar uses the same two controls to show one exact
value, including every asset in a semicolon-separated region or era list.
Find duplicate assets writes "Duplicate KUIDs" into the box and shows every
asset using a kuid another asset uses; Find assets with multiple versions
writes "Multiple versions" and shows every kind of kuid open in two different
versions; Find conflicting assets writes "Conflicting assets" and shows every
kuid whose open copies say different things about the asset.  The table
remembers both halves and re-applies them whenever rows are added or taken away.
"""

from __future__ import annotations

from typing import Callable

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QWidget,
)

from ..asset import GRID_COLUMNS, Asset
from .table import (
    DUPLICATE_BY_CONFLICT,
    DUPLICATE_BY_KUID,
    DUPLICATE_BY_VERSIONS,
    AssetTable,
)

__all__ = ["FilterBar"]

#: first item of the dropdown: the filter looks in every column at once
ALL_COLUMNS = "All columns"

#: what the box says while one of the views that look for assets coming more
#: than once is on show, so it is not mistaken for a text search
DUPLICATE_TEXT = "Duplicate KUIDs"
VERSIONS_TEXT = "Multiple versions"
CONFLICT_TEXT = "Conflicting assets"

#: the phrase each of those views puts in the box
BOX_TEXT = {
    DUPLICATE_BY_KUID: DUPLICATE_TEXT,
    DUPLICATE_BY_VERSIONS: VERSIONS_TEXT,
    DUPLICATE_BY_CONFLICT: CONFLICT_TEXT,
}


class FilterBar(QWidget):
    """The "Filter content:" box with its clear button, and the "Apply on" dropdown."""

    #: fires after the table has been re-filtered, for the window's count label
    refiltered = pyqtSignal()

    def __init__(self, table: AssetTable, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.table = table
        #: while a Statistics property is being written into the box, the two
        #: widgets still need their own signals so Qt can show the clear button
        self._setting_property = False

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 2)

        self.caption = QLabel("Filter content:", self)
        layout.addWidget(self.caption)
        self.filter_field = QLineEdit(self)
        self.filter_field.setClearButtonEnabled(True)
        self.filter_field.setPlaceholderText("KUID, username, kind...")
        layout.addWidget(self.filter_field, 1)

        layout.addWidget(QLabel("Apply on", self))
        self.columns = QComboBox(self)
        self.columns.addItem(ALL_COLUMNS)
        self.columns.addItems(GRID_COLUMNS)
        self.columns.setToolTip("Filter every column at once, or just the one you pick")
        layout.addWidget(self.columns)

        self.filter_field.textChanged.connect(self._refilter)
        self.columns.currentIndexChanged.connect(self._refilter)

    def _refilter(self) -> None:
        """Show only the rows the box says, in the column the dropdown picked."""
        if self._setting_property:
            return
        column = self.columns.currentIndex() - 1
        self.table.set_filter(self.filter_field.text(), None if column < 0 else column)
        self.refiltered.emit()

    def _show_controls(self, column_name: str, text: str) -> int:
        """Put what is being shown into both controls, without filtering yet.

        Returns the dropdown's index for the column, or -1 when the listing has
        no such column.  The guard lets the widgets see their own changes - Qt
        needs them to put the clear button in the box - while stopping the two
        signals from filtering with the half-written state.
        """
        index = self.columns.findText(column_name)
        if index < 0:
            return -1
        self._setting_property = True
        try:
            self.columns.setCurrentIndex(index)
            self.filter_field.setText(text)
        finally:
            self._setting_property = False
        return index

    def filter_property(
        self,
        column_name: str,
        text: str,
        asset_filter: Callable[[Asset], bool],
    ) -> None:
        """Show one exact property value, as a double-clicked Statistics bar asks.

        The box and the dropdown say what is being shown, so the ordinary clear
        button and a change of column take the listing back to text filtering.
        """
        index = self._show_controls(column_name, text)
        if index < 0:
            return
        self.table.set_filter(text, index - 1, asset_filter=asset_filter)
        self.refiltered.emit()

    def filter_duplicates(self, by: str = DUPLICATE_BY_KUID) -> int:
        """Show the assets that come more than once; returns how many do.

        ``by`` is the table's answer to what counts twice over - one kuid two
        assets use, one class of kuid met in two versions, or one kuid whose
        copies say different things about themselves - and it decides which
        phrase goes in the box.  The box holds that phrase so the view is not
        mistaken for a text search; clearing it, or picking another column,
        goes back to the whole listing.
        """
        index = self._show_controls("KUID", BOX_TEXT.get(by, DUPLICATE_TEXT))
        if index < 0:
            return 0
        shown = self.table.set_duplicate_filter(by)
        self.refiltered.emit()
        return shown

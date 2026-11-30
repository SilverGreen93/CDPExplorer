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
The table remembers both halves and re-applies them whenever rows are added
or taken away.
"""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QWidget,
)

from ..asset import GRID_COLUMNS
from .table import AssetTable

__all__ = ["FilterBar"]

#: first item of the dropdown: the filter looks in every column at once
ALL_COLUMNS = "All columns"


class FilterBar(QWidget):
    """The "Filter content:" box with its clear button, and the "Apply on" dropdown."""

    #: fires after the table has been re-filtered, for the window's count label
    refiltered = pyqtSignal()

    def __init__(self, table: AssetTable, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.table = table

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
        column = self.columns.currentIndex() - 1
        self.table.set_filter(self.filter_field.text(), None if column < 0 else column)
        self.refiltered.emit()

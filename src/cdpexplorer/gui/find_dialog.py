"""The search box: type something, press Find again for the next one.

A modeless window, so the listing stays on screen while the search runs -
which is the whole point of it: the search is over the rows a person is
looking at, and a modal dialog would hide them.
"""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal, Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

__all__ = ["FindDialog"]


class FindDialog(QDialog):
    """A box with the text to look for and a button to keep looking.

    :sig find_next: ``(text, case_sensitive)`` for each search to run, the
        first one when the box is opened with something already typed.
    """

    find_next = pyqtSignal(str, bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Find")
        self.setModal(False)
        # closing it hides it rather than destroying it, so reopening keeps the
        # text that was being looked for
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)

        self.edit = QLineEdit(self)
        self.edit.setClearButtonEnabled(True)
        self.edit.setPlaceholderText("KUID, name, kind...")
        self.match_case = QCheckBox("Match case", self)
        find_button = QPushButton("&Find next", self)
        find_button.setDefault(True)
        close_button = QPushButton("Close", self)

        top = QHBoxLayout()
        top.addWidget(QLabel("Find what:", self))
        top.addWidget(self.edit)
        bottom = QHBoxLayout()
        bottom.addWidget(self.match_case)
        bottom.addStretch(1)
        bottom.addWidget(find_button)
        bottom.addWidget(close_button)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(bottom)

        self.edit.returnPressed.connect(find_button.click)
        find_button.clicked.connect(self._search)
        close_button.clicked.connect(self.close)

    def start(self, text: str = "") -> None:
        """Show the box, with ``text`` filled in, and search for it at once."""
        self.show()
        self.raise_()
        self.activateWindow()
        if text:
            self.edit.setText(text)
        self.edit.selectAll()
        if self.edit.text():
            self._search()

    def _search(self) -> None:
        self.find_next.emit(self.edit.text(), self.match_case.isChecked())

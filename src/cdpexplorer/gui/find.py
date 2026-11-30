"""The panel the listing is searched from: one box, two ticks and three buttons.

It is a dock stood at the bottom of the window rather than a box of its own on
top of it, so the listing stays exactly where it was while the search runs -
which is the whole point of it: the search is over the rows a person is
looking at.  The panel holds the questions and the answers as words; which
characters the answers are made of is the business of ``search.py``, and
moving the selection is the table's.

Two questions are asked by ticking a box rather than by typing an answer:
whether the letters have to match, and whether the text counts only where it
stands as a word of its own.

The two keys that repeat a search belong to the panel rather than to a menu,
so they answer from wherever the keyboard is - including the Find box itself -
and stop answering as soon as the panel is put away.

Nothing here asks the window anything: what happened is sent out as a sentence
for the status line, which is where the program says anything at all.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QCheckBox,
    QDockWidget,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .table import AssetTable

__all__ = ["FindPanel", "PANEL_TITLE"]

#: the panel's own name: it has no title bar to show it in, so the name is there
#: for anything that asks a widget what it is
PANEL_TITLE = "Find"


class FindPanel(QDockWidget):
    """The box, the two tick boxes, the buttons, and the two things they ask for."""

    #: what just happened - found it, or did not - for the window's status line,
    #: which hears it from the window and nothing else
    reported = pyqtSignal(str)

    def __init__(self, table: AssetTable, parent=None) -> None:
        super().__init__(PANEL_TITLE, parent)
        self.table = table
        # part of the window, not a little window of its own: no title bar to
        # drag it by and nothing to float it away or close it from, since the
        # panel has a Close button that says what it is for
        self.setTitleBarWidget(QWidget())
        self.setFeatures(QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)
        self.setAllowedAreas(Qt.DockWidgetArea.BottomDockWidgetArea)
        self.setWidget(self._box_and_buttons())

        # Escape puts the panel away, but only while one of its own boxes has the
        # keyboard: everywhere else the key belongs to the listing
        self.escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self.escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.escape.activated.connect(self.close_panel)

        # Repeating a search is asked for by a key rather than by a menu, so the
        # key answers from wherever the keyboard stands, the Find box included.
        # A window shortcut answers only while its own widget is on screen, which
        # is what puts the keys away with the panel.
        self.next_key = QShortcut(QKeySequence("F3"), self)
        self.next_key.setContext(Qt.ShortcutContext.WindowShortcut)
        self.next_key.activated.connect(self.find_next)

        self.previous_key = QShortcut(QKeySequence("Shift+F3"), self)
        self.previous_key.setContext(Qt.ShortcutContext.WindowShortcut)
        self.previous_key.activated.connect(self.find_previous)
        self.hide()

    # -- what the panel is made of --------------------------------------------
    def _box_and_buttons(self) -> QWidget:
        """The box over its label, and the things beside it.

        The two tick boxes are one over the other, and so are the two searches,
        because each pair does one thing at a different size: the same search
        forwards and back.
        """
        row = QWidget(self)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(8, 4, 8, 4)

        boxes = QGridLayout()
        boxes.addWidget(QLabel("Find:"), 0, 0)
        self.find_field = QLineEdit(row)
        self.find_field.setPlaceholderText("the text to look for")
        self.find_field.returnPressed.connect(self.find_next)
        boxes.addWidget(self.find_field, 0, 1)
        boxes.setColumnStretch(1, 1)
        layout.addLayout(boxes, 1)

        ticks = QWidget(row)
        column = QVBoxLayout(ticks)
        column.setContentsMargins(0, 0, 0, 0)
        self.match_case = QCheckBox("Match case", ticks)
        column.addWidget(self.match_case)

        self.whole_word = QCheckBox("Whole word", ticks)
        self.whole_word.setToolTip("Only find the text where it stands on its own")
        column.addWidget(self.whole_word)
        layout.addWidget(ticks)

        searches = QVBoxLayout()
        self.find_next_button = QPushButton("Find next (F3)", row)
        self.find_next_button.clicked.connect(self.find_next)
        searches.addWidget(self.find_next_button)

        self.find_prev_button = QPushButton("Find prev (Shift+F3)", row)
        self.find_prev_button.clicked.connect(self.find_previous)
        searches.addWidget(self.find_prev_button)

        layout.addLayout(searches)

        self.close_button = QPushButton("Close", row)
        self.close_button.clicked.connect(self.close_panel)
        layout.addWidget(self.close_button)
        return row

    # -- bringing it up and putting it away -----------------------------------
    def open(self) -> None:
        """Bring the panel up with the keyboard in the Find box.

        The kuid of the selected asset is offered as the thing to look for,
        because selecting an asset and then asking for its kind is how a search
        usually starts here.
        """
        asset = self.table.current_asset()
        if asset is not None:
            self.find_field.setText(asset.kuid_text)
        self.show()
        self.find_field.setFocus(Qt.FocusReason.OtherFocusReason)
        self.find_field.selectAll()

    def close_panel(self) -> None:
        """Put the panel away and give the keyboard back to the listing.

        The panel going out of sight is also what puts away its two search keys,
        which answer only while the panel is on screen.
        """
        self.hide()
        self.table.setFocus(Qt.FocusReason.OtherFocusReason)

    # -- the two things the panel can be asked to do ---------------------------
    def find_next(self) -> None:
        """Put the selection on the next row that says the text.

        From wherever the selection stands, and from the top of the listing once
        the bottom of it has been reached: going over the whole listing once is
        what tells a person there is nowhere else.
        """
        sought = self.find_field.text()
        if not sought:
            self.reported.emit("Nothing to look for")
            return
        here = self.table.currentRow()
        row = self.table.find_row(
            sought, match_case=self._letters_matter(),
            whole_word=self._only_whole_words(), after=here,
        )
        if row < 0:
            self.reported.emit(f"Nothing in the listing says {sought}")
            return
        self._select(row)
        around = ", from the top of the listing again" if here >= 0 and row <= here else ""
        self.reported.emit(f"Found on row {row + 1}{around}")

    def find_previous(self) -> None:
        """Put the selection on the last row before the current one.

        The same ring as *Find next* gone round the other way, so the key can be
        held down and the rows come back again in order, the top of the listing
        joined to the bottom of it.
        """
        sought = self.find_field.text()
        if not sought:
            self.reported.emit("Nothing to look for")
            return
        here = self.table.currentRow()
        row = self.table.previous_row(
            sought, match_case=self._letters_matter(),
            whole_word=self._only_whole_words(), before=here,
        )
        if row < 0:
            self.reported.emit(f"Nothing in the listing says {sought}")
            return
        self._select(row)
        around = ", from the bottom of the listing again" if here >= 0 and row >= here else ""
        self.reported.emit(f"Found on row {row + 1}{around}")

    # -- the parts that are not decisions -------------------------------------
    def _letters_matter(self) -> bool:
        """Whether the letters have to match, which is the first tick box's answer."""
        return self.match_case.isChecked()

    def _only_whole_words(self) -> bool:
        """Whether the text counts only where it stands on its own, which is what
        the second tick box says; ``search.py`` puts the rings about the search
        when it is ticked.
        """
        return self.whole_word.isChecked()

    def _select(self, row: int) -> None:
        """Put the selection on a row and bring it into sight."""
        self.table.selectRow(row)
        self.table.scrollToItem(self.table.item(row, 0))

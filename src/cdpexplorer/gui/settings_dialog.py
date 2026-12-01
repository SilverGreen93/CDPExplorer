"""Settings: what an extracted asset's file is called, and who made it.

There is very little to set, so there is no tabbed wall of options: three boxes,
the first naming an extracted asset by a pattern with the example name right
under it - the point of the box is seeing the name the pattern makes as you type,
which is also why the two ticks that change that name sit in the same box - the
second saying what shape the files an unpacking writes come out in, and the
third the one setting that reaches out of the program: whether the Author column
is allowed to ask Auran whose account an author id is, and the button that throws
those answers away again.

What happens when the file is already there is not here: the window asks about
that file when an extraction runs into one, so the answer is given at the moment
it is needed rather than remembered from some earlier run.

The pattern is plain text with placeholders written into it: ``$kuid``,
``$username`` and ``$build`` stand for those details of the asset, and
everything else - underscores, dashes, words - is written into the file name
as it was typed.  The ``.cdp`` extension is always the one added at the end.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QCheckBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..asset import Asset
from ..authors import AuthorCache
from ..filenames import DEFAULT_PATTERN, PLACEHOLDERS, NameStyle, export_name
from ..kuid import Kuid
from ..settings import Settings

__all__ = ["SettingsDialog"]

#: an asset made up to name, so the example says something without a file open
_SAMPLE = Asset(
    kuid=Kuid("<kuid:474195:10010>"),
    username="Class 55 090 Deltic",
    kind="traincar",
    trainz_build=2.4,
)


class SettingsDialog(QDialog):
    """A box that reads and writes the settings file.

    Nothing is written until OK is pressed, so a box opened by accident can be
    closed without changing anything - the author name cache included, which is
    why the Clear button says what it has agreed to do rather than doing it on
    the spot.
    """

    def __init__(
        self,
        settings: Settings,
        parent: QWidget | None = None,
        authors: AuthorCache | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.settings = settings
        #: whose names are on show, and whose cache the Clear button empties
        self.authors = authors if authors is not None else AuthorCache()
        #: whether OK is going to delete the cache file
        self._clear_cache = False

        name_group = QGroupBox("Exported file/folder naming conventions", self)
        form = QFormLayout(name_group)

        self.pattern = QLineEdit(self.settings.file_name_pattern, self)
        self.pattern.setPlaceholderText(DEFAULT_PATTERN)
        self.pattern.textChanged.connect(self._update_example)
        form.addRow("Pattern:", self.pattern)

        self.preview = QLabel(self)
        self.preview.setTextFormat(Qt.TextFormat.RichText)
        self.preview.setWordWrap(True)
        form.addRow("Example:", self.preview)

        self.placeholders = QLabel(
            "Usable placeholders: " + ", ".join(f"<code>{p}</code>" for p in PLACEHOLDERS)
            + ". Anything else is written as it stands.",
            self,
        )
        self.placeholders.setTextFormat(Qt.TextFormat.RichText)
        self.placeholders.setWordWrap(True)
        form.addRow(self.placeholders)

        self.underscores = QCheckBox("Use underscores instead of spaces", self)
        self.underscores.setChecked(self.settings.use_underscores)
        self.underscores.stateChanged.connect(self._update_example)
        self.underscores.setToolTip(
            "Use underscores instead of spaces in filenames if filesystem handles them better."
        )

        self.kuid2 = QCheckBox("Always use explicit kuid2 in filenames", self)
        self.kuid2.setChecked(self.settings.use_kuid2)
        self.kuid2.stateChanged.connect(self._update_example)
        self.kuid2.setToolTip(
            "Name kuids in kuid2 format for consistent sorting in file managers.\n"
            "Negative kuids are kept in kuid format."
        )

        # both ticks change the name the pattern makes, so they sit in the same
        # box as it, under the example they can be seen changing
        form.addRow(self.underscores)
        form.addRow(self.kuid2)

        files_group = QGroupBox("Unpacking settings", self)
        files_box = QVBoxLayout(files_group)
        # one tick and nothing else, so the box keeps the height that fits it and
        # leaves the slack in the dialog to the boxes that have something to say
        files_group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

        self.config_text = QCheckBox("Convert config.chump to config.txt", self)
        self.config_text.setChecked(self.settings.config_as_text)
        self.config_text.setToolTip(
            "Keep the original binary config.chump or convert it to an editable format."
        )
        files_box.addWidget(self.config_text)

        author_group = QGroupBox("Author names", self)
        author_box = QVBoxLayout(author_group)

        self.resolve_authors = QCheckBox("Resolve Author IDs to account names", self)
        self.resolve_authors.setChecked(self.settings.resolve_authors)
        self.resolve_authors.setToolTip(
            "Ask Auran servers which account each author id belongs to\n"
            "and cache the answers in local_assets.tdx"
        )
        author_box.addWidget(self.resolve_authors)

        self.cache_note = QLabel(self)
        self.cache_note.setWordWrap(True)
        author_box.addWidget(self.cache_note)

        self.clear_cache = QPushButton("Clear the cache", self)
        self.clear_cache.clicked.connect(self._say_whether_the_cache_goes)
        author_box.addWidget(self.clear_cache)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )

        layout = QVBoxLayout(self)
        layout.addWidget(name_group)
        layout.addWidget(files_group)
        layout.addWidget(author_group)
        layout.addWidget(buttons)

        # the layout's own size is cramped; take a third more width than it
        # asks for so the pattern box and the placeholder line have room to
        # be read on one line each
        hint = self.sizeHint()
        self.resize(hint.width() * 4 // 3, hint.height())

        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        self._update_example()
        self._show_cache()

    # ------------------------------------------------------------------
    def _chosen_pattern(self) -> str:
        """The pattern on screen; a blank one still has to name something."""
        return self.pattern.text().strip() or DEFAULT_PATTERN

    def _update_example(self) -> None:
        """Show what the sample asset would be called under the pattern on screen."""
        style = NameStyle(
            use_underscores=self.underscores.isChecked(),
            use_kuid2=self.kuid2.isChecked(),
            pattern=self._chosen_pattern(),
        )
        name = export_name(_SAMPLE, ".", style).name
        self.preview.setText(f"<b>{name}.cdp</b>")

    # ------------------------------------------------------------------
    # the author name cache
    # ------------------------------------------------------------------
    def _names_line(self) -> str:
        """How many account names are known, in the words the note starts with."""
        if self.authors.broken:
            return self.authors.broken
        known = len(self.authors)
        if not known:
            return (
                "No account names are known yet, so every account on show is a "
                "number - the ids that are not accounts are named either way."
            )
        where = self.authors.where.name
        return f"{where} holds {known} account name{'s' if known != 1 else ''}."

    def _show_cache(self) -> None:
        """Say what is in the cache, or what OK is going to do to it."""
        if self._clear_cache:
            self.cache_note.setText(
                "OK will delete the cache and start fresh, so the names already on "
                "screen go back to being numbers. Press again to keep them."
            )
        else:
            self.cache_note.setText(self._names_line())
        self.clear_cache.setText("Keep the cache" if self._clear_cache else "Clear the cache")

    def _say_whether_the_cache_goes(self) -> None:
        """Agree, or disagree, to emptying the cache when OK is pressed.

        Nothing is deleted here: the box's rule is that closing it without OK
        changes nothing, and a cache is worth as much as a setting.
        """
        self._clear_cache = not self._clear_cache
        self._show_cache()

    def _accept(self) -> None:
        self.settings.file_name_pattern = self._chosen_pattern()
        self.settings.use_underscores = self.underscores.isChecked()
        self.settings.use_kuid2 = self.kuid2.isChecked()
        self.settings.config_as_text = self.config_text.isChecked()
        self.settings.resolve_authors = self.resolve_authors.isChecked()
        if self._clear_cache:
            self.authors.clear()
        self.accept()

"""Settings: what an extracted asset's file is called, and when it is kept.

There is very little to set, so there is no tabbed wall of options: one
pattern, two ticks and one choice about collisions, with the example name
right under the pattern box - the point of the box is seeing the name the
pattern makes as you type it.

The pattern is plain text with placeholders written into it: ``$kuid``,
``$username`` and ``$build`` stand for those details of the asset, and
everything else - underscores, dashes, words - is written into the file name
as it was typed.  The ``.cdp`` extension is always the one added at the end.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QCheckBox,
    QVBoxLayout,
    QWidget,
)

from ..asset import Asset
from ..chump import SavePolicy
from ..filenames import DEFAULT_PATTERN, PLACEHOLDERS, NameStyle, export_name
from ..kuid import Kuid
from ..settings import Settings

__all__ = ["SettingsDialog"]

#: how each save policy is described to a person, rather than by its key
_POLICY_LABELS = {
    SavePolicy.RENAME.value: "Add a number and keep both",
    SavePolicy.OVERWRITE.value: "Overwrite the file",
    SavePolicy.SKIP.value: "Skip the file",
}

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
    closed without changing anything.
    """

    def __init__(self, settings: Settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.settings = settings

        name_group = QGroupBox("Name an extracted asset after", self)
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
            + ". Anything else is written as it stands; the <code>.cdp</code> "
            "extension is always added at the end.",
            self,
        )
        self.placeholders.setTextFormat(Qt.TextFormat.RichText)
        self.placeholders.setWordWrap(True)
        form.addRow(self.placeholders)

        self.underscores = QCheckBox("Use underscores instead of spaces", self)
        self.underscores.setChecked(self.settings.use_underscores)
        self.underscores.stateChanged.connect(self._update_example)

        self.kuid2 = QCheckBox("Always use explicit kuid2 in filename", self)
        self.kuid2.setChecked(self.settings.use_kuid2)
        self.kuid2.stateChanged.connect(self._update_example)

        self.policy = QComboBox(self)
        for key, label in _POLICY_LABELS.items():
            self.policy.addItem(label, key)
        self._select_policy(self.settings.save_policy)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )

        layout = QVBoxLayout(self)
        layout.addWidget(name_group)
        layout.addWidget(self.underscores)
        layout.addWidget(self.kuid2)
        layout.addWidget(QLabel("If a file of that name is already there:", self))
        layout.addWidget(self.policy)
        layout.addWidget(buttons)

        # the layout's own size is cramped; take a third more width than it
        # asks for so the pattern box and the placeholder line have room to
        # be read on one line each
        hint = self.sizeHint()
        self.resize(hint.width() * 4 // 3, hint.height())

        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        self._update_example()

    # ------------------------------------------------------------------
    def _chosen_pattern(self) -> str:
        """The pattern on screen; a blank one still has to name something."""
        return self.pattern.text().strip() or DEFAULT_PATTERN

    def _select_policy(self, key: str) -> None:
        index = self.policy.findData(key)
        self.policy.setCurrentIndex(index if index >= 0 else 0)

    def _update_example(self) -> None:
        """Show what the sample asset would be called under the pattern on screen."""
        style = NameStyle(
            use_underscores=self.underscores.isChecked(),
            use_kuid2=self.kuid2.isChecked(),
            pattern=self._chosen_pattern(),
        )
        name = export_name(_SAMPLE, ".", style).name
        self.preview.setText(f"<b>{name}.cdp</b>")

    def _accept(self) -> None:
        self.settings.file_name_pattern = self._chosen_pattern()
        self.settings.use_underscores = self.underscores.isChecked()
        self.settings.use_kuid2 = self.kuid2.isChecked()
        self.settings.save_policy = str(self.policy.currentData())
        self.accept()

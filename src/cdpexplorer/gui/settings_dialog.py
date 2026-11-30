"""Settings: what an extracted asset's file is called, and when it is kept.

There is very little to set, so there is no tabbed wall of options: three
names, two ticks and one choice about collisions, with a line showing what a
real asset's file would be called under the settings on screen.  The preview is
the point of the box - the rest is obvious once the name it produces is.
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
    QCheckBox,
    QVBoxLayout,
    QWidget,
)

from ..asset import Asset
from ..chump import SavePolicy
from ..filenames import NameStyle, export_name
from ..kuid import Kuid
from ..settings import PART_CHOICES, PART_NONE, Settings

__all__ = ["SettingsDialog"]

#: how each save policy is described to a person, rather than by its key
_POLICY_LABELS = {
    SavePolicy.RENAME.value: "Add a number and keep both",
    SavePolicy.OVERWRITE.value: "Replace the file",
    SavePolicy.SKIP.value: "Leave the file alone",
}

#: an asset made up to name, so the preview says something without a file open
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

        parts_group = QGroupBox("Name an extracted asset after", self)
        form = QFormLayout(parts_group)
        self.part_boxes: list[QComboBox] = []
        for index, part in enumerate(self._read_parts()):
            box = QComboBox(self)
            box.addItems(PART_CHOICES)
            box.setCurrentText(part)
            box.currentIndexChanged.connect(self._update_preview)
            self.part_boxes.append(box)
            form.addRow(f"Part {index + 1}:", box)

        self.underscores = QCheckBox("Use underscores instead of spaces", self)
        self.underscores.setChecked(self.settings.use_underscores)
        self.underscores.stateChanged.connect(self._update_preview)

        self.kuid2 = QCheckBox("Use the kuid2 form, which includes the version", self)
        self.kuid2.setChecked(self.settings.use_kuid2)
        self.kuid2.stateChanged.connect(self._update_preview)

        self.policy = QComboBox(self)
        for key, label in _POLICY_LABELS.items():
            self.policy.addItem(label, key)
        self._select_policy(self.settings.save_policy)

        self.preview = QLabel(self)
        self.preview.setTextFormat(Qt.TextFormat.RichText)
        self.preview.setWordWrap(True)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )

        layout = QVBoxLayout(self)
        layout.addWidget(parts_group)
        layout.addWidget(self.underscores)
        layout.addWidget(self.kuid2)
        layout.addSpacing(8)
        layout.addWidget(QLabel("If a file of that name is already there:", self))
        layout.addWidget(self.policy)
        layout.addSpacing(8)
        layout.addWidget(self.preview)
        layout.addWidget(buttons)

        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        self._update_preview()

    # ------------------------------------------------------------------
    def _read_parts(self) -> list[str]:
        """The three name parts as the settings file has them."""
        return self.settings.file_name_parts

    def _select_policy(self, key: str) -> None:
        index = self.policy.findData(key)
        self.policy.setCurrentIndex(index if index >= 0 else 0)

    def _chosen_parts(self) -> list[str]:
        parts = [box.currentText() for box in self.part_boxes]
        # three of nothing would put an asset's file in a directory called ".cdp"
        if all(part == PART_NONE for part in parts):
            parts[0] = PART_CHOICES[0]
        return parts

    def _update_preview(self) -> None:
        """Show what the sample asset would be called under these choices."""
        style = NameStyle(self._chosen_parts(), self.underscores.isChecked(), self.kuid2.isChecked())
        name = export_name(_SAMPLE, ".", style).name
        self.preview.setText(f"<b>{name}.cdp</b>")

    def _accept(self) -> None:
        self.settings.file_name_parts = self._chosen_parts()
        self.settings.use_underscores = self.underscores.isChecked()
        self.settings.use_kuid2 = self.kuid2.isChecked()
        self.settings.save_policy = str(self.policy.currentData())
        self.accept()

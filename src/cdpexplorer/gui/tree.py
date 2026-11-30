"""The tree on the left: which files are open, and what each asset holds.

The tree is a map of what the window has read, not a second listing: one
fixed root, "All opened files", a branch per CDP file, a leaf-branch per
asset's kuid, and under each asset the files and folders it carries, in the
order the pack lists them.  It never sorts, because the pack's own order is
what somebody unpacking an asset expects to see.

The tree follows the listing: it is rebuilt from the same assets the table
shows whenever a file is opened or closed, so the two can never disagree.
Picking an asset's kuid in the tree is a way to find it in the listing,
which is the one thing here worth doing back.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QTreeWidget, QTreeWidgetItem

from ..asset import Asset

__all__ = ["FileTree", "ROOT_LABEL"]

#: the tree's fixed root: everything opened hangs under it
ROOT_LABEL = "All opened files"

#: what an asset's own item remembers: its kuid as the listing spells it
_KUID_ROLE = Qt.ItemDataRole.UserRole


class FileTree(QTreeWidget):
    """The read-only tree of opened files, their assets and their contents."""

    #: the kuid of the asset somebody picked, for the window to select in the listing
    asset_chosen = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setUniformRowHeights(True)
        # an asset's files sit four levels down, and the style's usual step
        # of 20 px a level leaves no room for a name like
        # "block2-block5_a.texture.txt": take half of what the style asks
        # for, so the tree still keeps its proportions on other styles
        self.setIndentation(self.indentation() // 2)
        self.itemClicked.connect(self._clicked)
        self._root = QTreeWidgetItem(self, [ROOT_LABEL])
        self._root.setExpanded(True)

    def set_assets(self, assets: list[Asset]) -> None:
        """Rebuild the tree from the assets on screen, grouped by their file.

        The files keep the order they were opened in, and the assets keep
        the order each file lists them, so the tree says what the listing
        says.
        """
        self._root.takeChildren()
        files: dict = {}
        for asset in assets:
            file_item = files.get(asset.source)
            if file_item is None:
                name = asset.source.name if asset.source else "(unknown)"
                file_item = QTreeWidgetItem(self._root, [name])
                file_item.setToolTip(0, str(asset.source))
                file_item.setExpanded(True)
                files[asset.source] = file_item
            self._add_asset(file_item, asset)
        self._root.setExpanded(True)

    # ------------------------------------------------------------------
    def _add_asset(self, file_item: QTreeWidgetItem, asset: Asset) -> None:
        """The asset's kuid, and under it every file and folder it holds."""
        kuid_item = QTreeWidgetItem(file_item, [asset.kuid_text])
        kuid_item.setData(0, _KUID_ROLE, asset.kuid_text)
        folders: dict[str, QTreeWidgetItem] = {}
        for path in asset.contents:
            parts = path.split("/")
            parent = kuid_item
            prefix = ""
            for folder in parts[:-1]:
                prefix += folder + "/"
                item = folders.get(prefix)
                if item is None:
                    item = QTreeWidgetItem(parent, [folder])
                    folders[prefix] = item
                parent = item
            QTreeWidgetItem(parent, [parts[-1]])

    def _clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        """A picked asset's kuid asks the window for that row in the listing."""
        kuid = item.data(0, _KUID_ROLE)
        if kuid:
            self.asset_chosen.emit(str(kuid))

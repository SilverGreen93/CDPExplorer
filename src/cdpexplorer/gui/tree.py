"""The tree on the left: which files are open, and what each asset holds.

The tree is a map of what the window has read, not a second listing: one
fixed root, "All opened files", a branch per CDP file, a leaf-branch per
asset's kuid, and under each asset the files and folders it carries, in the
order the pack lists them.  It never sorts, because the pack's own order is
what somebody unpacking an asset expects to see.

A file's branch is added shut, showing only its name: a pack of a thousand
assets would otherwise spill every one of them, and every file inside every
one of them, over the window the moment it is opened.  One click on the branch
is what asks to see them.  The root is the one branch that is always open,
because it holds the names of the files rather than the contents of one.

"Filter files:" above the tree tucks away what the typed text does not name,
whether that is a file, an asset's kuid, a folder or one file inside an
asset.  A branch stays when anything under it is named, and stays open, so a
match is never shut behind a collapsed branch; clearing the box brings back
the tree exactly as its branches were opened before.

The tree follows the listing: a pack that is opened adds its branches below the
ones already there, and a pack taken off rebuilds the tree from what is left, so
the two can never disagree.
And a pick answers back: anything under a file - the file, a kuid, a folder,
one texture - narrows the listing to that one pack, the root opens it back
to every pack, and a kuid picks its row as well.  The listing answers in
kind: double-clicking a row opens the tree down to that asset, so all the
files it holds are in sight.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from ..asset import Asset

__all__ = [
    "ASSET_FOLDER_ROLE",
    "ASSET_FILE_ROLE",
    "ASSET_KUID_ROLE",
    "FILE_SOURCE_ROLE",
    "FileTree",
    "TreeFilterBar",
    "ROOT_LABEL",
]

#: the tree's fixed root: everything opened hangs under it
ROOT_LABEL = "All opened files"

#: what an asset's own item remembers: its kuid as the listing spells it.  The
#: window reads it too, to find a branch's asset in the listing.
ASSET_KUID_ROLE = Qt.ItemDataRole.UserRole

#: what a file's own item remembers: the path it was read from, which is how a
#: pick in the tree tells the listing which pack to show, and how a right
#: click on the branch knows which rows are its own
FILE_SOURCE_ROLE = Qt.ItemDataRole.UserRole + 1

#: what a branch under an asset remembers about itself: the path of the file or
#: the folder inside the asset, spelled the way the pack lists it.  The window
#: unpacking one of an asset's files needs both: the path, to know what to write,
#: and which of the two it is, because one file is asked about by name where a
#: folder is asked about by folder.
ASSET_FILE_ROLE = Qt.ItemDataRole.UserRole + 2
ASSET_FOLDER_ROLE = Qt.ItemDataRole.UserRole + 3


class FileTree(QTreeWidget):
    """The read-only tree of opened files, their assets and their contents."""

    #: the kuid of the asset somebody picked, and the file that asset's branch
    #: hangs under, for the window to select in the listing: the same kuid can be
    #: open in two packs, and then the kuid alone says nothing about which
    asset_chosen = pyqtSignal(str, str)

    #: the file the picked branch hangs under, empty for the root: what the
    #: listing narrows itself to
    file_chosen = pyqtSignal(str)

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
        #: what "Filter files:" holds, so a rebuild filters the new branches too
        self.filter_text = ""
        #: how the branches stood before a filter opened more of them
        self._opened: dict[str, bool] | None = None

    def set_assets(self, assets: list[Asset]) -> None:
        """Rebuild the tree from the assets on screen, grouped by their file.

        The files keep the order they were opened in, and the assets keep
        the order each file lists them, so the tree says what the listing
        says.  A file that was already on the tree keeps the way somebody had
        it open; a file that is new comes in shut, with its assets out of sight
        until its branch is clicked.  Whatever is written in "Filter files:" is
        applied to the new branches at once.
        """
        standing: dict[str, bool] = {}
        for row in range(self._root.childCount()):
            branch = self._root.child(row)
            standing[str(branch.data(0, FILE_SOURCE_ROLE) or "")] = branch.isExpanded()
        self._root.takeChildren()
        branches: dict[str, QTreeWidgetItem] = {}
        for asset in assets:
            key = str(asset.source)
            branch = branches.get(key)
            if branch is None:
                branch = self._file_branch(asset, standing.get(key, False))
                branches[key] = branch
            self._add_asset(branch, asset)
        self._root.setExpanded(True)
        self.set_filter_text(self.filter_text)

    def add_assets(self, assets: list[Asset]) -> None:
        """Branches for more assets, beside the branches that are already there.

        This is :meth:`set_assets` without the rebuilding: the files already on
        the tree keep every item they have and the way somebody had them open,
        and only the new ones are made, so opening one more pack costs that pack
        and nothing else.  A file that is new comes in shut, as a new branch
        always does; a file already on the tree takes the new assets into its own
        branch, which is what opening the same pack twice looks like.

        "Filter files:" is applied to the new branches, because the old ones are
        already settled: a pack opened after something was typed in the box falls
        under it like any other.
        """
        branches: dict[str, QTreeWidgetItem] = {}
        for row in range(self._root.childCount()):
            branch = self._root.child(row)
            branches[str(branch.data(0, FILE_SOURCE_ROLE) or "")] = branch

        fresh: list[QTreeWidgetItem] = []
        for asset in assets:
            key = str(asset.source)
            branch = branches.get(key)
            if branch is None:
                branch = self._file_branch(asset)
                branches[key] = branch
                fresh.append(branch)
            self._add_asset(branch, asset)

        self._root.setExpanded(True)
        needle = self.filter_text.strip().casefold()
        if needle:
            for branch in fresh:
                self._filter_branch(branch, needle)
            self._root.setHidden(False)

    def _file_branch(self, asset: Asset, expanded: bool = False) -> QTreeWidgetItem:
        """The branch of the file an asset was read out of.

        A CMPA archive says more about itself in its header than a CDP does, and
        the asset remembers what it said: the name comes back as
        ``5kuids.cmpa (v0)`` or ``pack.cmpa (v1, b3.3)``, so the version the
        archive was written with and the Trainz build that wrote it are visible
        without opening anything.  A CDP has nothing to add and is left plain.
        """
        name = asset.source.name if asset.source else "(unknown)"
        if asset.file_note:
            name = f"{name} ({asset.file_note})"
        branch = QTreeWidgetItem(self._root, [name])
        branch.setToolTip(0, str(asset.source))
        branch.setData(0, FILE_SOURCE_ROLE, str(asset.source))
        branch.setExpanded(expanded)
        return branch

    # ------------------------------------------------------------------
    # filtering
    # ------------------------------------------------------------------
    def set_filter_text(self, text: str) -> None:
        """Hide the branches ``text`` does not name; empty shows everything.

        A match at any level is enough: name a file and its assets come with
        it, name one texture and the road to it - the file, the kuid, any
        folder - stays open so the match can be seen.
        """
        self.filter_text = text
        needle = text.strip().casefold()
        if needle:
            if self._opened is None:
                self._opened = self._branch_states()
            self._filter_branch(self._root, needle)
            # the root is fixed: an empty-looking tree says more than no tree
            self._root.setHidden(False)
            self._root.setExpanded(True)
        else:
            self._unhide(self._root)
            if self._opened is not None:
                self._restore(self._opened)
                self._opened = None

    def _filter_branch(self, item: QTreeWidgetItem, needle: str) -> bool:
        """Whether this item or anything under it is named; the rest are hidden.

        Depth first: an item that is not named itself still stays when a
        child's recursion reports a match further down.
        """
        if needle in item.text(0).casefold():
            item.setHidden(False)
            item.setExpanded(True)
            self._unhide(item)
            return True
        kept = False
        for row in range(item.childCount()):
            if self._filter_branch(item.child(row), needle):
                kept = True
        item.setHidden(not kept)
        if kept:
            item.setExpanded(True)
        return kept

    def _unhide(self, item: QTreeWidgetItem) -> None:
        """Every descendant of ``item`` back in sight; their opening is left alone."""
        for row in range(item.childCount()):
            child = item.child(row)
            child.setHidden(False)
            self._unhide(child)

    # ------------------------------------------------------------------
    # remembering how far the branches were opened
    # ------------------------------------------------------------------
    def _branch_states(self) -> dict[str, bool]:
        """Every branch that has children, by where it hangs in the tree."""
        states: dict[str, bool] = {}
        self._collect(self._root, states)
        return states

    def _collect(self, item: QTreeWidgetItem, states: dict[str, bool]) -> None:
        if item.childCount():
            states[_path_of(item)] = item.isExpanded()
            for row in range(item.childCount()):
                self._collect(item.child(row), states)

    def _restore(self, states: dict[str, bool]) -> None:
        """The opening of a filter run undone; new branches get their default."""
        self._reopen(self._root, states)

    def _reopen(self, item: QTreeWidgetItem, states: dict[str, bool]) -> None:
        if item.childCount():
            # a branch that was not there when the filter started is opened
            # as a fresh one always is: only the root, never a file or an asset
            path = _path_of(item)
            item.setExpanded(states[path] if path in states else _default_open(item))
            for row in range(item.childCount()):
                self._reopen(item.child(row), states)

    # ------------------------------------------------------------------
    def _add_asset(self, file_item: QTreeWidgetItem, asset: Asset) -> None:
        """The asset's kuid, and under it every file and folder it holds.

        Each branch under the kuid carries its own path inside the asset, so a
        right click down there can say both which asset it belongs to and which
        of that asset's files or folders was clicked on: see
        :data:`ASSET_FILE_ROLE` and :data:`ASSET_FOLDER_ROLE`.
        """
        kuid_item = QTreeWidgetItem(file_item, [asset.kuid_text])
        kuid_item.setData(0, ASSET_KUID_ROLE, asset.kuid_text)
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
                    item.setData(0, ASSET_FOLDER_ROLE, prefix[:-1])
                    folders[prefix] = item
                parent = item
            leaf = QTreeWidgetItem(parent, [parts[-1]])
            leaf.setData(0, ASSET_FILE_ROLE, path)

    def reveal_asset(self, asset: Asset) -> bool:
        """Open the tree down to one asset, with everything under it in sight.

        The window does this when a row of the listing is double-clicked: the
        row has already said which asset is meant, and the tree is the place
        that shows what the asset holds.  The branch is picked out too, so the
        tree says which of the open files it came from.

        ``"Filter files:"`` tucked the way there away?  It is opened up for the
        reveal - somebody asked to see this asset - and the filter puts it back
        the way it was when the box is cleared.
        """
        item = self._asset_branch(asset)
        if item is None:
            return False
        parent = item.parent()
        while parent is not None:
            parent.setHidden(False)
            parent.setExpanded(True)
            parent = parent.parent()
        item.setHidden(False)
        self._unhide(item)
        self._open_below(item)
        self.setCurrentItem(item)
        self.scrollToItem(item)
        return True

    def _asset_branch(self, asset: Asset) -> QTreeWidgetItem | None:
        """The branch of one asset: its own file first, then the kuid inside it.

        Two open packs can hold the same kuid, so the kuid alone would not
        settle which branch is meant.  The tree is rebuilt from the listing, so
        an asset on screen has a branch; an asset that is not there says so.
        """
        wanted = str(asset.source)
        for row in range(self._root.childCount()):
            file_item = self._root.child(row)
            if str(file_item.data(0, FILE_SOURCE_ROLE) or "") != wanted:
                continue
            for child_row in range(file_item.childCount()):
                child = file_item.child(child_row)
                if str(child.data(0, ASSET_KUID_ROLE) or "") == asset.kuid_text:
                    return child
        return None

    def _open_below(self, item: QTreeWidgetItem) -> None:
        """``item`` and every branch under it, unfolded."""
        if item.childCount():
            item.setExpanded(True)
            for row in range(item.childCount()):
                self._open_below(item.child(row))

    def _clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        """What a pick asks of the window: the pack to show, the asset to select.

        Anything under a file names that file - the file itself, an asset's
        kuid, a folder, one texture inside an asset - because the question
        the eyes asked was "which pack is this from?".  The root names no
        file, which is how the whole listing comes back.

        A kuid comes with that file's name beside it, because two open packs
        can hold one kuid: the listing needs both to pick the row the cursor
        stood over rather than the first twin it happens to come to.
        """
        source = item.data(0, FILE_SOURCE_ROLE)
        if source is None and item is not self._root:
            source = self._owning_file(item)
        self.file_chosen.emit(str(source or ""))
        kuid = item.data(0, ASSET_KUID_ROLE)
        if kuid:
            self.asset_chosen.emit(str(kuid), str(source or ""))

    def _owning_file(self, item: QTreeWidgetItem) -> str:
        """The file a branch deeper than the file itself belongs to.

        Up to the child of the root, which is the file's own branch; the
        root has no file of its own, and says so with an empty name.
        """
        parent = item.parent()
        while parent is not None and parent is not self._root:
            item = parent
            parent = item.parent()
        if parent is None:
            return ""
        return str(item.data(0, FILE_SOURCE_ROLE) or "")


class TreeFilterBar(QWidget):
    """The "Filter files:" box over the tree, with its clear button."""

    def __init__(self, tree: FileTree, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tree = tree

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 2)

        self.caption = QLabel("Filter files:", self)
        layout.addWidget(self.caption)

        self.filter_field = QLineEdit(self)
        self.filter_field.setClearButtonEnabled(True)
        self.filter_field.setPlaceholderText("KUID, file, folder...")
        self.filter_field.setToolTip(
            "Hide everything the text does not name - a .cdp file, an asset's "
            "kuid, a folder or a file inside an asset"
        )
        layout.addWidget(self.filter_field, 1)

        self.filter_field.textChanged.connect(tree.set_filter_text)


def _path_of(item: QTreeWidgetItem) -> str:
    """Where an item hangs: its names, from the root down.

    A folder called ``b`` under one asset and a ``b`` under another are two
    branches, so the whole run of names is the key, not the name alone.
    """
    parts = []
    while item is not None:
        parts.append(item.text(0))
        item = item.parent()
    return "/".join(reversed(parts))


def _default_open(item: QTreeWidgetItem) -> bool:
    """A fresh branch's opening: the root only, since a file's branch comes shut."""
    return item is not None and item.parent() is None

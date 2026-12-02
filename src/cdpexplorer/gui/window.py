"""The window: menus on top, the file tree on the left, the filtered listing on
the right, a status line below.

The window holds no parsing of its own: :mod:`cdpexplorer.chump` reads a CDP
file, passing a CMPA archive on to :mod:`cdpexplorer.cmpa`, and :mod:`.table`
shows what came back.  What lives here is the ordering of the commands, the
dialogs, and the small decisions about when to bother a person with a question:
opening a file never asks for confirmation, extracting always says where the
files went.

Files are read as they are dropped or added, and the listing grows; "Close all"
empties it.  Nothing is written anywhere without being asked for - the one
exception being the names of the files opened lately, which File > Recent files
offers back and ``recent.json`` beside the settings keeps so a pack does not
have to be hunted for a second time.

Two things take long enough to be worth watching rather than waiting for: reading
a folder of packs, and writing a run of them back out.  Both are done on a thread
of their own (:mod:`.open` and :mod:`.extract`), both fill the bar in the status
line as they go, and both are stopped by the Cancel button beside it - after the
file in hand, never in the middle of one.  What a stopped run has already done
stays done: files read stay on the listing, files written stay on disk.  Writing
out the files inside the assets - unpacking rather than extracting - is the same
kind of run again (:mod:`.unpack`), and shares the bar, the button and the
questions about the files already in the way.

The Asset menu and a right click are the same menu: the same items in the same
words, one asset's items when one asset is picked out, the listing's when a run
of them are, and an extraction or an unpacking either way.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import NamedTuple

from PyQt6.QtCore import QModelIndex, QPoint, Qt
from PyQt6.QtGui import QAction, QKeySequence
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
    QTreeWidgetItem,
)

from .. import export
from ..asset import Asset
from ..authors import AuthorCache, reserved_name
from ..chump import (
    ChumpError,
    SavePolicy,
    extract_assets,
    pack_assets,
    target_path,
    write_asset,
)
from ..filenames import NameStyle, export_name
from ..lzss import LzssError
from ..recent import RecentFiles
from ..settings import Settings
from ..unpack import UnpackRequest, planned_files, unpack_file
from .about import ABOUT_TITLE, about_html
from .authors import AuthorWorker
from .extract import ExtractWorker
from .filter import FilterBar
from .open import OpenWorker
from .resources import APP_TITLE, DISPLAY_NAME, DROP_HINT, window_icon
from .settings_dialog import SettingsDialog
from .statistics import StatisticsDialog, asset_matches
from .table import (
    DUPLICATE_BY_CONFLICT,
    DUPLICATE_BY_KUID,
    DUPLICATE_BY_VERSIONS,
    AssetTable,
)
from .tree import (
    ASSET_FILE_ROLE,
    ASSET_FOLDER_ROLE,
    ASSET_KUID_ROLE,
    FILE_SOURCE_ROLE,
    FileTree,
    TreeFilterBar,
)
from .unpack import UnpackWorker

__all__ = ["CdpWindow"]

#: the extensions the window reads: what a drop must be, and what the open
#: dialog's "all supported" entry offers.  What a file really is comes from its
#: first four bytes, so these are only what the dialogs and the drop offer.
_OPEN_SUFFIXES = (".cdp", ".cdp2", ".chump", ".cmpa")

#: what the file dialog offers.  All four at once comes first, because that
#: is what the eyes want when the question is "which pack is in this folder";
#: the kinds on their own follow for a folder full of one or the other.
#: Inside one entry Qt wants the patterns space separated - the semicolons are
#: what split the entries apart, doubled so they are not read as a pattern.
_FILE_FILTER = (
    "All supported files (" + " ".join(f"*{suffix}" for suffix in _OPEN_SUFFIXES) + ")"
    ";;Trainz CDP files (*.cdp)"
    ";;Trainz CDP2 files (*.cdp2)"
    ";;Chump files (*.chump)"
    ";;CMPA archives (*.cmpa)"
    ";;All files (*)"
)

#: what the two save dialogs offer, so a listing is not written to a name a
#: spreadsheet would not open
_TXT_FILTER = "Text files (*.txt);;All files (*)"
_CSV_FILTER = "CSV files (*.csv);;All files (*)"

#: what the extraction dialog offers.  A .cdp and a .cdp2 are the same
#: container - the game names the packs it downloads with the second ending -
#: so both can be written, and the ending asked for is the one written.  A loose
#: .chump is the one kind this program does not write, so it is not offered
_CDP_FILTER = "CDP files (*.cdp);;CDP2 files (*.cdp2)"

#: the endings that are taken off the name the extraction dialog was answered
#: with and put back on by :func:`cdpexplorer.chump.write_asset`
_WRITE_SUFFIXES = (".cdp", ".cdp2")


def _written_suffix(typed: str, chosen: str) -> str:
    """The ending a save dialog's answer is written under.

    A name that already carries one of the two pack endings is written under
    that one, because the person typed it.  A name that says nothing takes the
    kind the dialog was left on: the two endings are the same container, so the
    choice is about what somebody sees in a folder, and the kind they picked out
    of the dialog is the answer to that.  A loose ``.chump`` is the one kind this
    program cannot write, so a name ending that way is a name and nothing more,
    and the default ``.cdp`` goes on the end of it.
    """
    if typed in _WRITE_SUFFIXES:
        return typed
    return ".cdp2" if "cdp2" in (chosen or "").lower() else ".cdp"


class _Unpack(NamedTuple):
    """What one unpacking was asked for, and what the click that asked stood for.

    A click on the root, on a pack or on an asset's kuid wants everything those
    assets carry, and is answered by a folder to write into.  A click on one of
    the files or folders listed under an asset wants that part alone - and one
    file of them, the one case, is answered by a file name rather than a folder,
    because a person who picked ``black.tga`` wants that file, not a structure.
    """

    #: the assets to take files out of, and how much of each
    requests: list[UnpackRequest]
    #: whether the click stood on a single file of one asset
    one_file: bool = False


class CdpWindow(QMainWindow):
    """The main window: a listing of assets from one or more CDP files."""

    def __init__(self, paths: list[str] | None = None) -> None:
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.setAcceptDrops(True)
        icon = window_icon()
        if icon:
            self.setWindowIcon(icon)

        self.settings = Settings()

        #: which packs were opened last, newest first, in a file of its own beside
        #: the settings: File > Recent files reads it and an opening writes it
        self.recent = RecentFiles()

        #: the list is written as it is opened, so the window holds on to the menu
        self.recent_menu = None

        #: the Statistics window while it is open: modeless, so it needs a
        #: reference of its own to outlive the menu click that opened it
        self.statistics: StatisticsDialog | None = None

        #: the account names learned for author ids, in a file of its own beside
        #: the settings
        self.authors = AuthorCache()
        #: the lookup that is asking, when one is
        self.author_worker: AuthorWorker | None = None
        #: ids this session has asked about, so no id is asked twice
        self._asked_ids: set[int] = set()
        #: ids heard about while a lookup was going, asked when it is through
        self._pending_ids: set[int] = set()
        #: why the last request failed, for saying so once the asking is over
        self._author_why = ""

        #: what a right-click menu was asked about, until that menu closes
        self._clicked_assets: list[Asset] | None = None
        #: and whether it was asked about as a pack rather than as one asset
        self._clicked_as_group = False
        #: and what an unpacking would write, when the click stood down among one
        #: asset's files or folders rather than on the asset itself
        self._clicked_unpack: _Unpack | None = None

        self.table = AssetTable()
        # the filter box sits right above the listing, so what it holds is
        # always what the listing below is showing
        listing = QWidget()
        box = QVBoxLayout(listing)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        self.filter_bar = FilterBar(self.table, listing)
        self.filter_bar.refiltered.connect(self.show_count)
        box.addWidget(self.filter_bar)
        box.addWidget(self.table)

        # the tree of opened files stands to the left of the filter and the
        # listing, on a splitter of its own so a person can widen it when an
        # asset holds a folder called "block2-block5_a.texture.txt"
        self.file_tree = FileTree()
        self.file_tree.file_chosen.connect(self._show_file)
        self.file_tree.asset_chosen.connect(
            lambda kuid, source: self.table.select_asset(kuid, source)
        )
        panel = QWidget()
        left = QVBoxLayout(panel)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(0)
        self.tree_filter_bar = TreeFilterBar(self.file_tree, panel)
        left.addWidget(self.tree_filter_bar)
        left.addWidget(self.file_tree)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(panel)
        splitter.addWidget(listing)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([280, 620])
        self.setCentralWidget(splitter)
        # a double click on a row asks what that asset holds, which is what the
        # tree answers; it is not a quicker way to write a file out
        self.table.doubleClicked.connect(self._reveal_in_tree)
        # the Asset menu follows the listing, because it is the menu a right
        # click shows and both should be about the same thing
        self.table.itemSelectionChanged.connect(self._refresh_asset_commands)

        # a right click asks the same questions as the Asset menu, about the
        # thing under the cursor: one asset, or a whole pack
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_menu)
        self.file_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.file_tree.customContextMenuRequested.connect(self._tree_menu)

        #: the run the window is waiting on: reading, extracting or unpacking
        self.worker: ExtractWorker | UnpackWorker | OpenWorker | None = None
        #: which of the two that is, for the status line; None when nothing is
        self._run_kind: str | None = None
        #: why the files of the current reading run could not be read, as
        #: ``(name, reason)`` for one box at the end rather than a box for each
        self._refused: list[tuple[str, str]] = []
        #: and what that run has put on the listing so far: how many assets, and
        #: the last file they came from, which is what its last line says
        self._read_assets = 0
        self._read_last = ""
        #: and which files it got through, which are the ones the Recent files
        #: menu learns about when the run is through
        self._read_paths: list[Path] = []
        self._build_menus()
        self._refresh_asset_commands()
        self._build_status_bar()
        self._restore_size()

        if self.settings.broken:
            self.status_message(self.settings.broken)
        elif self.recent.broken:
            # the list of packs opened lately is a convenience, so a list that
            # cannot be read is a line in the status bar and nothing more
            self.status_message(self.recent.broken)
        else:
            self.status_message("Add a CDP file, or drop one here.")

        # the one question that is asked rather than defaulted, and asked before
        # anything can be read: it decides whether opening a pack may ask Auran
        self._ask_about_author_names()

        if paths:
            self.open_paths(paths)

    # ------------------------------------------------------------------
    # the chrome
    # ------------------------------------------------------------------
    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        self._add(file_menu, "&Open file...", QKeySequence.StandardKey.Open, self.add_files)
        # the packs opened lately, so a person does not have to find them again
        self._recent_menu(file_menu)
        self._add(file_menu, "&Close all", "Ctrl+W", self.close_all)
        file_menu.addSeparator()
        # everything below the line is asked about the opened packs as a whole -
        # the root of the tree - whatever the listing happens to have selected,
        # because somebody at the File menu is working with files, not rows
        self._add(file_menu, "Export &KUID list...", None, self.export_all_kuids)
        self._add(file_menu, "Export &Asset list...", None, self.export_all_names)
        self._add(file_menu, "Export Asset &details...", "Ctrl+E", self.export_all_details)
        file_menu.addSeparator()
        self._add(file_menu, "Extract as &individual CDPs...", "Ctrl+X", self.extract_all)
        self._add(file_menu, "&Pack to CDP...", "Ctrl+P", self.pack_all)
        self._add(file_menu, "&Unpack all files to...", "Ctrl+U", self.unpack_all)
        file_menu.addSeparator()
        self._add(file_menu, "E&xit", "Alt+F4", self.close)

        edit_menu = self.menuBar().addMenu("&Edit")
        # the same rule as the File menu: the whole listing, every pack
        self._add(edit_menu, "Copy &KUID list", "Ctrl+K", self.copy_kuid_list)
        self._add(edit_menu, "Copy Asset &list", "Ctrl+L", self.copy_asset_list)
        self._add(edit_menu, "Copy Asset &details", None, self.copy_all_rows)
        edit_menu.addSeparator()
        self._add(edit_menu, "Setting&s...", "Ctrl+,", self.open_settings)

        self._asset_menu = self.menuBar().addMenu("&Asset")
        self._build_asset_commands(self._asset_menu)

        tools_menu = self.menuBar().addMenu("&Tools")
        self._add(tools_menu, "&Statistics...", None, self.show_statistics)
        self._add(tools_menu, "Find duplicate assets", None, self.find_duplicate_assets)
        self._add(
            tools_menu,
            "Find assets with multiple versions",
            None,
            self.find_multiple_versions,
        )
        self._add(
            tools_menu, "Find conflicting assets", None, self.find_conflicting_assets
        )

        help_menu = self.menuBar().addMenu("&Help")
        self._add(help_menu, "&About...", None, self.show_about)

    def _add(self, menu, text: str, shortcut, slot) -> QAction:
        """One menu item, with its shortcut if it has one."""
        action = QAction(text, self)
        if shortcut:
            action.setShortcut(shortcut)
        action.triggered.connect(slot)
        menu.addAction(action)
        return action

    def _recent_menu(self, file_menu) -> None:
        """The File menu's Recent files submenu: the packs opened lately, and a way to forget them.

        The names change as packs are opened, so the submenu is written out when
        one is opened and again as the menu opens; with ten names at most there is
        nothing to gain by being cleverer.  The window keeps hold of the menu
        because it is the window that rewrites it.
        """
        self.recent_menu = file_menu.addMenu("Recent &files")
        self.recent_menu.aboutToShow.connect(self.fill_recent_menu)
        self.fill_recent_menu()

    # ------------------------------------------------------------------
    # the asset commands, shared by the Asset menu and a right click
    # ------------------------------------------------------------------
    def _build_asset_commands(self, menu) -> None:
        """One set of actions for both the Asset menu and every right-click menu.

        The Asset menu is the context menu: the same items, the same words, the
        same shortcuts printed beside them, because both places are filled from
        the two lists written here.  Which half the Asset menu shows follows
        the listing - one asset picked out, or a run of them - and the two keys
        are written on both halves, on the item of each half that does the same
        thing: Ctrl+C a kuid or a list of them, Ctrl+I the kuid and name of one
        asset or of every asset in the run.  Only one half is ever shown, so the
        two items sharing a key never compete for the key: what is on screen is
        what the key does.

        Extracting, packing and unpacking have no shortcut here: Ctrl+X, Ctrl+P
        and Ctrl+U belong to the File menu's "Extract as individual CDPs...",
        "Pack to CDP..." and "Unpack all files to...", which are the same three
        jobs asked about the opened packs as a whole, and one key cannot mean two
        things at once.

        Packing sits between the two because it is the extraction asked the other
        way round: a run of assets gathered into one file rather than a pack
        taken apart into many.  It is only on the listing's half of the menu, and
        on the tree's root and pack branches, because one asset on its own is one
        pack already, which is what "Extract as individual CDP..." writes.

        A ``None`` in a group is a line between its kinds of command: the copies
        from the exports, and the exports from the extracting, packing and
        unpacking at the end, which are the jobs that write files rather than
        words.  The item both halves have, "Copy Asset details", is written twice:
        a menu keeps one item in one place, and the two halves put it in different
        places.

        The third group is the shortest, because there is less to ask of a file
        inside an asset than of an asset: it is the menu of a click down among
        the files and folders listed under a kuid, and it offers the unpacking
        alone.  Everything else on the menu is about the asset, and the asset's
        own branch is one click up the tree.
        """
        self._one_items = [
            self._asset_action("Copy &KUID", "Ctrl+C", self.copy_kuid),
            self._asset_action("Copy &Asset", "Ctrl+I", self._copy_line),
            self._asset_action("Copy Asset &details", None, self._copy_rows),
            None,
            self._asset_action("E&xtract as individual CDP...", None, self._extract_these),
            self._asset_action("&Unpack files to...", None, self._unpack_these),
        ]
        self._many_items = [
            self._asset_action("Copy &KUID list", "Ctrl+C", self._copy_kuid_list),
            self._asset_action("Copy Asset &list", "Ctrl+I", self._copy_asset_list),
            self._asset_action("Copy Asset &details", None, self._copy_rows),
            None,
            self._asset_action("E&xport KUID list...", None, self._export_kuids),
            self._asset_action("Export &Asset list...", None, self._export_names),
            self._asset_action("Export Asset details...", None, self._export_rows),
            None,
            self._asset_action("Extract as individual &CDPs...", None, self._extract_these),
            self._asset_action("&Pack to CDP...", None, self._pack_these),
            self._asset_action("Unpack &files to...", None, self._unpack_these),
        ]
        self._content_items = [
            self._asset_action("&Unpack to...", None, self._unpack_these),
        ]
        self._one_shown = self._fill_asset_commands(menu, self._one_items)
        self._many_shown = self._fill_asset_commands(menu, self._many_items)

    def _asset_action(self, text: str, shortcut, slot) -> QAction:
        """One asset command: what it says, what it does, and its shortcut."""
        action = QAction(text, self)
        if shortcut:
            action.setShortcut(shortcut)
        action.triggered.connect(slot)
        return action

    def _fill_asset_commands(self, menu, group: list) -> list:
        """Put one group of the asset commands in a menu.

        Returns what went in, separators included, which is what the Asset menu
        later hides and shows again as the selection changes.
        """
        shown = []
        for item in group:
            if item is None:
                shown.append(menu.addSeparator())
            else:
                menu.addAction(item)
                shown.append(item)
        return shown

    def _refresh_asset_commands(self) -> None:
        """Show the Asset menu the half the listing asks for, and name it for it.

        Hidden, not greyed out: an item that is not about what is selected
        should not be there to be read at all.  The menu's own word follows the
        same rule - "Assets" over a run of rows, "Asset" over one - so the menu
        bar says which of the two halves is coming before it is opened.
        """
        many = len(self._asked_about()) > 1
        self._asset_menu.setTitle("&Assets" if many else "&Asset")
        for item in self._one_shown:
            item.setVisible(not many)
        for item in self._many_shown:
            item.setVisible(many)

    def _asked(self) -> list[Asset]:
        """The assets the asset commands work on right now.

        A right click names them, and keeps naming them while its menu is
        open; once the menu is gone the menu bar and the keyboard take what the
        listing has selected, which is what a click in the Asset menu sees.
        """
        if self._clicked_assets is not None:
            return self._clicked_assets
        return self._asked_about()

    def _asked_one(self) -> Asset | None:
        """The one asset the commands work on, or None when there is not one."""
        assets = self._asked()
        if len(assets) == 1:
            return assets[0]
        if not assets:
            self.status_message("No asset is selected.")
        return None

    def _asked_many(self) -> list[Asset]:
        """The assets the listing commands work on; nothing at all says so."""
        assets = self._asked()
        if not assets:
            self.status_message("No asset is selected.")
        return assets

    def _build_status_bar(self) -> None:
        """The status line, and to its right what a long run shows while it goes.

        The bar and the Cancel button belong to whichever run is going - reading
        files in, or writing them out - and are only on show while one is: a
        status line that permanently carries a greyed out button is a thing to
        wonder about rather than a thing to use.
        """
        bar = self.statusBar()
        self.lbl_status = QLabel(self.settings.broken or "Ready.")
        self.lbl_count = QLabel("0 assets.")
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(160)
        self.progress.setVisible(False)
        self.btn_cancel = QPushButton("Cancel", self)
        self.btn_cancel.setToolTip(
            "Stop this run after the file being worked on; what has already been "
            "read or written is left as it is"
        )
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self._cancel_run)
        bar.addWidget(self.lbl_status, 1)
        bar.addPermanentWidget(self.progress)
        bar.addPermanentWidget(self.btn_cancel)
        bar.addPermanentWidget(self.lbl_count)

    def _restore_size(self) -> None:
        """Open as big as the window was last closed - maximized if it was.

        The maximized state is put on before the window is ever shown, so it
        arrives maximized rather than growing in front of the eyes.  The size
        remembered beside it is the one the window goes back to when the
        maximized state is dropped, which is why a maximized window does not
        write the screen's size as its own.
        """
        width = int(self.settings.get("window_width", 0, as_=int) or 0)
        height = int(self.settings.get("window_height", 0, as_=int) or 0)
        if width > 100 and height > 100:
            self.resize(width, height)
        else:
            self.resize(900, 520)
        if self.settings.get("window_maximized", as_=bool):
            self.setWindowState(Qt.WindowState.WindowMaximized)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        """Remember the size and the maximized state before the window goes away."""
        maximized = self.isMaximized()
        size = self.normalGeometry().size() if maximized else self.size()
        self.settings.set("window_width", size.width())
        self.settings.set("window_height", size.height())
        self.settings.set("window_maximized", maximized)
        if self.worker is not None and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait(3000)
        if self.author_worker is not None and self.author_worker.isRunning():
            self.author_worker.stop()
            self.author_worker.wait(3000)
        if self.statistics is not None:
            self.statistics.close()
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # the run that is going, whichever of them it is
    # ------------------------------------------------------------------
    #: how each kind of run is named in a sentence, for the status line
    _RUN_NAMES = {
        "reading": "Reading the files",
        "extracting": "Extracting",
        "unpacking": "Unpacking",
        "looking up": "Looking up account names",
    }

    @property
    def run_kind(self) -> str:
        """What the window is waiting on: ``"reading"``, ``"extracting"``,
        ``"unpacking"``, or empty.

        The bar in the status line and the Cancel button beside it belong to that
        run, so this is what says whether they are there for a reason.
        """
        return self._run_kind or ""

    def _start_run(self, worker, total: int, kind: str, message: str) -> None:
        """Show the bar and the Cancel button for a run that is about to start.

        ``finished`` is Qt's own signal that the thread is through, and it is
        what takes the bar away.  It arrives after anything the run emitted from
        inside itself, so the run's own summary is written first and the bar goes
        after it, whichever order the two were emitted in.
        """
        self._run_kind = kind
        self.progress.setMaximum(total)
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self.btn_cancel.setEnabled(True)
        self.btn_cancel.setVisible(True)
        worker.finished.connect(self._run_over)
        self.status_message(message)

    def _run_over(self) -> None:
        """Any run that has ended takes its bar and its button off show."""
        self._run_kind = None
        self.progress.setVisible(False)
        self.btn_cancel.setVisible(False)

    def _cancel_run(self) -> None:
        """Ask the run that is going to stop, and say that it has been asked.

        The button goes grey rather than away, because the run does not stop on
        the spot: it finishes the file in hand.  A button that has done its work
        and is still where it was is how the window says "I heard you, this file
        is still being worked on".
        """
        if self.worker is None or self._run_kind is None:
            return
        self.worker.stop()
        self.btn_cancel.setEnabled(False)
        self.status_message("Stopping after the file being worked on...")

    def _refuse_another_run(self) -> bool:
        """Turn away a second run while one is going; True means this one is off.

        One run at a time, because the bar in the status line and the Cancel
        button next to it can only stand for one thing at a time.  The files
        already read, or the ones already written, are left as they are: this is
        a refusal to start, not an undoing.
        """
        if self._run_kind is None:
            return False
        self.status_message(f"{self._RUN_NAMES[self._run_kind]} is still going; Cancel stops it.")
        return True

    def _warn_lines(self, lead: str, lines: list[str]) -> None:
        """One box for a run's troubles: the first ten lines, and how many more."""
        detail = "\n".join(lines[:10])
        more = "" if len(lines) <= 10 else f"\n... and {len(lines) - 10} more."
        QMessageBox.warning(self, DISPLAY_NAME, f"{lead}\n{detail}{more}")

    # ------------------------------------------------------------------
    # reading files
    # ------------------------------------------------------------------
    def add_files(self) -> None:
        """Ask for packs and list their assets below the ones on screen."""
        names, _ = QFileDialog.getOpenFileNames(
            self, "Open file", self._last_folder(), _FILE_FILTER
        )
        self.open_paths(names)

    def open_paths(self, paths: list[str]) -> None:
        """Read these packs on a thread of its own, each one listed as it arrives.

        The window reads none of them itself, however few there are: a folder of
        packs and one pack of a few hundred megabytes are the two moments a person
        wants to know how far along it is, and to stop it, and both are answered by
        the same bar and the same button.  The bar counts files, because files are
        what the run works through one at a time.
        """
        paths = [str(path) for path in paths]
        if not paths or self._refuse_another_run():
            return
        self._refused = []
        self._read_assets = 0
        self._read_last = ""
        self._read_paths = []
        self.worker = worker = OpenWorker(paths)
        worker.progressed.connect(self._read_progress)
        worker.file_read.connect(self._file_read)
        worker.file_refused.connect(self._file_refused)
        worker.completed.connect(self._open_done)
        self._start_run(worker, len(paths), "reading", f"Reading {len(paths)} files...")
        worker.start()

    def _read_progress(self, done: int, total: int) -> None:
        self.progress.setValue(done)
        self.status_message(f"Reading {done} of {total} files...")

    def _file_read(self, path: str, assets: list[Asset]) -> None:
        """One file's assets go onto the listing as soon as they are in hand.

        Added rather than re-shown: the rows and the branches already on screen
        stay exactly where they are, so the fortieth pack costs the fortieth pack
        rather than all forty.  A listing narrowed to one pack is opened back out,
        because a pack just opened is a pack the eyes want to see; whatever is
        written in the box above the listing is left exactly as it was written.
        """
        self._name_assets(assets)
        self.table.add_assets(assets)
        if self.table.file_filter:
            self.table.set_file_filter("")
        self.file_tree.add_assets(assets)
        self.show_count()
        self._refresh_asset_commands()
        self._read_assets += len(assets)
        self._read_last = Path(path).name
        self._read_paths.append(Path(path))
        self.status_message(f"{len(assets)} assets from {self._read_last}.")

    def _file_refused(self, path: str, message: str) -> None:
        """One file that could not be read; the run carries on with the next.

        The reason is the status line's, so it is read while the run is going,
        and it is kept as well: a box would sit on top of the run, and the run has
        nine more files to get through.  The name goes with it, because several
        packs can be open at once and "the tag at byte 4711" names nothing.
        """
        self._refused.append((Path(path).name, message))
        self.status_message(message)

    def _open_done(self, read: int, refused: int, stopped: bool) -> None:
        """The last line of a reading run, and one box for everything it refused.

        Naming one file rather than counting it, when there is only one, is what
        keeps the line the same as it always was for the ordinary case of opening
        one pack: "4 assets from sig_shunt.cdp2."
        """
        total = self.progress.maximum()
        if stopped:
            line = f"Stopped: {read} of {total} files read."
        elif not read:
            line = f"Nothing could be read: {self._refused_names(refused)}"
        else:
            where = self._read_last if read == 1 else f"{read} files"
            line = f"{self._read_assets} assets from {where}"
            if refused:
                line += f"; {refused} could not be read: {self._refused_names(refused)}"
            line += "."
        self.status_message(line)
        # the files that came through are the ones worth offering again; the ones
        # the run could not read are not, however much they were asked for
        self.remember_opened(self._read_paths)
        if self._refused:
            self._warn_lines("Some files could not be read:", [why for _, why in self._refused])
            self._refused = []
        # whatever the run listed that has no name for its author is worth
        # asking about now that the listing is as full as it is going to get
        self._start_author_lookup()

    def _refused_names(self, refused: int) -> str:
        """The files a reading run could not read, named but not at length."""
        names = ", ".join(name for name, _ in self._refused[:3])
        if refused > 3:
            names += f" and {refused - 3} more"
        return names

    # ------------------------------------------------------------------
    # the packs opened lately
    # ------------------------------------------------------------------
    def remember_opened(self, paths: list[Path]) -> None:
        """Note that these packs were opened, so the File menu can offer them again.

        Only a pack that came through is listed, which is why this waits until a
        reading run is through: a file that could not be read is not something a
        person will want offered back to them.  Should the list itself refuse to
        be written, that goes in the status bar - it is no reason to lose the
        listing that is on screen.
        """
        if not paths:
            return
        self.recent.remember_all(paths)
        self.fill_recent_menu()
        if self.recent.broken:
            self.status_message(self.recent.broken)

    def open_recent(self, path: Path) -> None:
        """File > Recent files: open one of the packs opened lately.

        This is the Open item with the finding done for you: the pack is read the
        same way, added to what is already listed rather than replacing it, and a
        run that is already going refuses it with the same line the Open item
        gets.
        """
        self.open_paths([str(path)])

    def fill_recent_menu(self) -> None:
        """Rewrite the Recent files menu: the names, then the way to forget them.

        Written out whenever a pack is opened and again whenever the menu is about
        to be shown; with ten names at most there is nothing to gain by being
        cleverer.  A pack that has gone missing since it was opened stays listed -
        it may be on a drive that is away, and come back - but it is greyed out
        rather than promise something that will fail.  Two packs of the same name
        are written out in full, because ``config.cdp`` standing twice in a menu
        is two entries nobody can tell apart.

        The old items are set aside for the event loop to delete rather than
        deleted here.  Choosing a name out of this menu comes back through this
        method, so clearing the menu outright would take the very item away from
        under Qt while it is still working out which item was chosen.
        """
        menu = self.recent_menu
        if menu is None:
            return
        for action in menu.actions():
            menu.removeAction(action)
            action.deleteLater()

        listed = self.recent.paths()
        names = [one.name for one in listed]
        shared = {name for name in names if names.count(name) > 1}
        for path in listed:
            action = menu.addAction(str(path) if path.name in shared else path.name)
            action.setEnabled(path.is_file())
            action.setToolTip(str(path))
            action.triggered.connect(lambda _checked=False, one=path: self.open_recent(one))
        if listed:
            menu.addSeparator()
        clear = menu.addAction("&Clear list")
        clear.setEnabled(bool(listed))
        clear.triggered.connect(self.clear_recent)

    def clear_recent(self) -> None:
        """File > Recent files > Clear list: forget which packs were opened."""
        self.recent.clear()
        self.fill_recent_menu()
        self.status_message("Cleared the list of recent files.")
        if self.recent.broken:
            self.status_message(self.recent.broken)

    def close_all(self) -> None:
        """Empty the listing."""
        self.table.clear_assets()
        self.file_tree.set_assets([])
        self.show_count()
        self._refresh_asset_commands()
        self.status_message("Closed.")

    def remove_file(self, source: str) -> None:
        """Take one opened pack off the listing, its branch and assets with it.

        The other way of :meth:`open_path`, and just as much about the listing:
        the file on disk is left where it is, so opening it again puts every row
        back.  The tree is rebuilt from what is left, which is how it keeps step
        with the listing after any other change to it.

        A listing narrowed to the pack that is going cannot stay narrowed to
        it, so every other pack is shown again; whatever is written in the box
        above the listing is left exactly as it was written.
        """
        kept = [asset for asset in self.table.assets if str(asset.source) != source]
        gone = len(self.table.assets) - len(kept)
        if not gone:
            self.status_message(f"{Path(source).name} is not on the listing.")
            return
        if self.table.file_filter == source:
            self.table.set_file_filter("")
        self.table.set_assets(kept)
        self.file_tree.set_assets(kept)
        self.show_count()
        self._refresh_asset_commands()
        self.status_message(f"Removed {Path(source).name}: {gone} assets off the listing.")

    # ------------------------------------------------------------------
    # taking things away
    # ------------------------------------------------------------------
    def copy_kuid_list(self) -> None:
        """Edit menu: every kuid of every opened pack, in one comma-separated run."""
        assets = self._whole_listing("copy")
        if assets:
            self._copy(export.kuid_list_text(assets), "kuid list")

    def copy_asset_list(self) -> None:
        """Edit menu: one line per opened asset, its kuid and its name."""
        assets = self._whole_listing("copy")
        if assets:
            self._copy(export.asset_list_text(assets), "asset list")

    def copy_all_rows(self) -> None:
        """Edit menu: every opened asset as CSV rows, columns the rows need."""
        assets = self._whole_listing("copy")
        if assets:
            self._copy(_rows_of(assets), "asset details")

    def copy_kuid(self) -> None:
        """Put the asset's kuid on the clipboard."""
        asset = self._asked_one()
        if asset is None:
            return
        self._copy(asset.kuid_text, "kuid")

    def _copy_line(self) -> None:
        """Put one asset on the clipboard as a line: its kuid, then its name."""
        asset = self._asked_one()
        if asset is None:
            return
        self._copy(export.asset_line(asset), "asset")

    def _copy_rows(self) -> None:
        """Put the assets on the clipboard as CSV rows, with no header row.

        The grid's columns, plus the Filename column when the rows spread over
        more than one pack: the same decision a saved listing makes, so a paste
        says the same thing about the same rows that the file would have.
        """
        assets = self._asked_many()
        if assets:
            self._copy(_rows_of(assets), "asset details")

    def _copy_kuid_list(self) -> None:
        """Put several kuids on the clipboard, separated by commas."""
        assets = self._asked_many()
        if assets:
            self._copy(export.kuid_list_text(assets), "kuid list")

    def _copy_asset_list(self) -> None:
        """Put several assets on the clipboard, one per line, this system's ending."""
        assets = self._asked_many()
        if assets:
            self._copy(export.asset_list_text(assets, end=os.linesep), "asset list")

    def _copy(self, text: str, what: str) -> None:
        QApplication.clipboard().setText(text)
        self.status_message(f"Copied the {what} to the clipboard.")

    def _whole_listing(self, what: str) -> list[Asset]:
        """Every asset that is open, which is what the File and Edit menus ask for.

        Those menus work on the opened packs as a whole - the root of the tree
        on the left - so what the listing has selected, and what the box above
        it has hidden, does not change what they write.  Nothing open says so,
        and writes nothing.
        """
        if not self.table.assets:
            self.status_message(f"There is nothing to {what}.")
            return []
        return self.table.assets

    # ------------------------------------------------------------------
    # writing a listing out
    # ------------------------------------------------------------------
    def export_all_kuids(self) -> None:
        """File menu: the kuids of every opened pack."""
        assets = self._whole_listing("export")
        if assets:
            self._write_kuids(assets)

    def export_all_names(self) -> None:
        """File menu: one line per opened asset."""
        assets = self._whole_listing("export")
        if assets:
            self._write_names(assets)

    def export_all_details(self) -> None:
        """File menu: every opened asset as a CSV file."""
        assets = self._whole_listing("export")
        if assets:
            self._write_rows(assets)

    def _export_kuids(self) -> None:
        """The asset commands' version: the kuids of what was asked about."""
        assets = self._asked_many()
        if assets:
            self._write_kuids(assets)

    def _export_names(self) -> None:
        """The asset commands' version: one line per asset asked about."""
        assets = self._asked_many()
        if assets:
            self._write_names(assets)

    def _export_rows(self) -> None:
        """The asset commands' version: the rows asked about as a CSV file."""
        assets = self._asked_many()
        if assets:
            self._write_rows(assets)

    def _write_kuids(self, assets: list[Asset]) -> None:
        """Ask for a .txt file and write every kuid into it, one after another."""
        self._write_listing("Export KUID list...", "kuids.txt", _TXT_FILTER, export.kuid_list_text(assets))

    def _write_names(self, assets: list[Asset]) -> None:
        """Ask for a .txt file and write one line per asset into it."""
        self._write_listing("Export Asset list...", "assets.txt", _TXT_FILTER, export.asset_list_text(assets))

    def _write_rows(self, assets: list[Asset]) -> None:
        """Ask for a .csv file and write the rows with a header row above them.

        Whether the Filename column goes in is decided by the rows themselves,
        exactly as the clipboard copies decide it: see
        :func:`cdpexplorer.export.detail_rows_text`.
        """
        self._write_listing(
            "Export Asset details...",
            "assets.csv",
            _CSV_FILTER,
            export.detail_rows_text(assets, header=True),
        )

    def _write_listing(self, title: str, stem: str, file_filter: str, text: str) -> None:
        """Ask for a file, starting where the listing points, and write into it."""
        suggested = str(Path(self._last_folder()) / stem)
        name, _ = QFileDialog.getSaveFileName(self, title, suggested, file_filter)
        if not name:
            return
        try:
            export.write_listing(name, text)
        except OSError as exc:
            self.status_message(f"Could not write {name}: {exc}")
            QMessageBox.warning(self, DISPLAY_NAME, f"Could not write the file:\n{exc}")
            return
        self.status_message(f"Wrote {name}.")

    # ------------------------------------------------------------------
    # the menu that follows a right click
    # ------------------------------------------------------------------
    def _table_menu(self, where: QPoint) -> None:
        """Right click on the listing: the menu of the row under the cursor."""
        row = self.table.rowAt(where.y())
        if row < 0:
            return
        # a right click inside a run of rows that were dragged out together
        # leaves that run alone - the menu is about all of them.  Anywhere
        # else the selection moves to the row under the cursor first, so the
        # listing says afterwards which row the menu worked on
        if not self.table.selectionModel().isRowSelected(row, QModelIndex()):
            self.table.selectRow(row)
        self._show_menu(self._asked_about(), self.table.viewport().mapToGlobal(where))

    def _tree_menu(self, where: QPoint) -> None:
        """Right click on the tree: the menu of the branch under the cursor.

        Nothing is selected and nothing is shown when the branch stands for no
        asset at all - which is only the case for a tree with nothing open in it.
        A folder or a file listed under an asset is part of an asset rather than
        an asset of its own, so its menu is short: unpacking that file or folder
        is the one thing there to ask, and the asset it belongs to is what the
        rest of the commands would have worked on, one branch up.
        """
        item = self.file_tree.itemAt(where)
        assets = self._assets_under(item) if item is not None else []
        if not assets:
            return
        self.file_tree.setCurrentItem(item)
        # a file's own branch can be taken out of the listing; the root, a kuid
        # and what hangs under a kuid cannot - they are not one pack
        source = item.data(0, FILE_SOURCE_ROLE)
        self._show_menu(
            assets,
            self.file_tree.viewport().mapToGlobal(where),
            self._branch_group(item),
            str(source) if source is not None else None,
            self._unpack_scope(item),
        )

    def _branch_group(self, item) -> list:
        """Which half of the asset commands a branch of the tree asks for.

        The root and a file's own branch stand for a pack, or for every pack
        that is open, and are always asked about as a group: the exports and the
        extract-to-a-folder are what somebody wants from a file, whether it
        happens to hold one asset or a hundred.  A kuid branch is one asset and
        gets that asset's items.  What hangs under a kuid is one file or folder
        of an asset, and gets the unpacking on its own.
        """
        if item is self.file_tree.topLevelItem(0) or item.data(0, FILE_SOURCE_ROLE) is not None:
            return self._many_items
        if _within_asset(item)[0]:
            return self._content_items
        return self._one_items

    def _unpack_scope(self, item) -> _Unpack | None:
        """What a click on one of an asset's files or folders asked to be unpacked.

        Nothing for every other branch: the root, a pack and an asset's own kuid
        are unpacked whole, and the answer for them is worked out from the
        listing when the item is pressed, the same as the other asset commands.
        """
        within, is_folder = _within_asset(item)
        if not within:
            return None
        assets = self._assets_under(item)
        if not assets:
            return None
        return _Unpack([UnpackRequest(assets[0], within)], one_file=not is_folder)

    def _asked_about(self) -> list[Asset]:
        """What the listing is being asked about, by menu or by keyboard.

        A drag across several rows is what makes a list, so several selected
        rows ask for the listing's commands and one row asks for the single
        asset's.  A row tucked out of sight by a filter is not selected, which
        is right: the commands work on what the eyes can see.
        """
        chosen = self.table.selected_assets()
        if len(chosen) > 1:
            return chosen
        current = self.table.current_asset()
        return [current] if current is not None else chosen

    def _assets_under(self, item) -> list[Asset]:
        """The listing rows a branch stands for, or nothing when it stands for none.

        Four branches answer: the root is every opened file, a file branch is
        that file's assets, a kuid branch is that one asset, and a folder or a
        file under a kuid is the asset it hangs under - part of an asset rather
        than an asset of its own, which is why that branch brings up the short
        menu rather than the asset's own.  A branch with no asset at or above it
        has no rows to answer with, which is what an empty answer says.

        One kuid open in two packs answers with the asset this branch hangs
        under, not with the first row that spells the same kuid: the file above
        the branch says which of the two the cursor was on.
        """
        if item is self.file_tree.topLevelItem(0):
            return self.table.assets
        source = item.data(0, FILE_SOURCE_ROLE)
        if source is not None:
            return self._assets_from_file(item)
        branch = _asset_branch_of(item)
        if branch is None:
            return []
        row = self.table.row_for_kuid(
            str(branch.data(0, ASSET_KUID_ROLE)), _file_of_branch(branch)
        )
        asset = self.table.asset_at(row) if row >= 0 else None
        return [asset] if asset is not None else []

    def _assets_from_file(self, item) -> list[Asset]:
        """The rows that came from the file a branch of the tree stands for."""
        source = item.data(0, FILE_SOURCE_ROLE)
        if source is None:
            return []
        return [asset for asset in self.table.assets if str(asset.source) == str(source)]

    def _show_menu(
        self,
        assets: list[Asset],
        at: QPoint,
        group: list | None = None,
        remove_from: str | None = None,
        unpack: _Unpack | None = None,
    ) -> None:
        """Show the asset commands as a menu at ``at``.

        The menu is filled from the same lists the Asset menu is filled from, so
        the words, the work and the printed shortcuts are the same in both places.
        What they work on is whatever was clicked on, until that menu closes.

        Which of the two halves is on show follows the count - one row picked
        out, or a run of them - unless the branch that was clicked says for
        itself, which a file branch and the root do: a pack is asked about as a
        pack, however many assets it happens to hold.  A branch down among an
        asset's files says so too, and brings the short group with it.

        The Asset menu keeps the other half hidden while the listing points at
        something else; a branch that stands for a run of assets still has to
        show its own items, so what is hidden is put on show for the length of
        this menu and hidden again afterwards.

        ``remove_from`` is the path of the pack a file branch stands for, and
        only that branch brings it: one more item below a line of its own, which
        is not an asset command and so is not in the Asset menu.  ``unpack`` is
        what a click on one of an asset's files or folders asked to have taken
        out, and only such a branch brings it: the unpacking item on the Asset
        menu and on every other branch works out its answer from the listing.
        """
        if not assets:
            return
        items = group if group is not None else (
            self._one_items if len(assets) == 1 else self._many_items
        )
        self._clicked_assets = assets
        #: what the click is being asked about as it is answered: the group's
        #: items work on the pack, which is what decides an extract's question
        self._clicked_as_group = items is self._many_items
        #: and which part of which asset an unpacking is about, when the click
        #: stood on one file or folder rather than on an asset
        self._clicked_unpack = unpack
        hidden = [item for item in items if item is not None and not item.isVisible()]
        for item in hidden:
            item.setVisible(True)
        try:
            menu = QMenu(self)
            self._fill_asset_commands(menu, items)
            if remove_from is not None:
                menu.addSeparator()
                action = QAction("&Remove", menu)
                action.setToolTip("Take this file off the listing; the file itself is left alone")
                action.triggered.connect(lambda: self.remove_file(remove_from))
                menu.addAction(action)
            menu.exec(at)
            menu.deleteLater()
        finally:
            self._clicked_assets = None
            self._clicked_as_group = False
            self._clicked_unpack = None
            for item in hidden:
                item.setVisible(False)

    # ------------------------------------------------------------------
    # extracting
    # ------------------------------------------------------------------
    def _extract_these(self) -> None:
        """Write the assets asked about out as CDP files of their own.

        One asset asks for the file to write it to, a pack for the folder to
        write them in, which is the difference between naming a destination and
        naming a place.  Either half of the Asset menu comes here, and the tree
        as well, and it is the half that was on show that says which of the two
        questions is being asked - not the count by itself, because a pack can
        hold one asset and its branch still offered the folder.
        """
        chosen = self._asked_many()
        if not chosen:
            return
        if len(chosen) == 1 and not self._clicked_as_group:
            self._extract_to_file(chosen[0])
        else:
            self._extract(chosen)

    def extract_all(self) -> None:
        """Write every asset on screen out as its own CDP file."""
        if not self.table.assets:
            self.status_message("There is nothing to extract.")
            return
        self._extract(self.table.assets)

    def _extract_to_file(self, asset: Asset) -> None:
        """Ask for one pack and write this one asset into it.

        Two endings are offered, because both are the same container: the asset
        comes out as a ``.cdp`` or as a ``.cdp2`` under whichever name it was
        given, which is how the game's own packs arrive.  The name typed decides
        between them when it carries an ending of its own, and the kind the
        dialog is left on decides when it does not.  A loose ``.chump`` is the
        one kind that cannot be written, so a name ending that way is taken as a
        name and written as a ``.cdp``.

        The name the dialog starts with is the one the settings ask for, less
        the ending that :func:`cdpexplorer.chump.write_asset` puts back on; the
        same is done to whatever the dialog was answered with, so an ending
        typed by hand or added by the dialog cannot turn into "x.cdp.cdp".
        Whatever is already at that name does not stop the write: a file asked
        for by name is a file that is wanted, and a name that is taken gets a
        number added.
        """
        folder = Path(asset.source).parent if asset.source else Path(self._last_folder())
        suggested = str(folder / self._name_without_suffix(asset))
        name, chosen_kind = QFileDialog.getSaveFileName(
            self, "Extract as individual CDP", suggested, _CDP_FILTER
        )
        if not name:
            return
        typed = Path(name).suffix.lower()
        base = name[: -len(typed)] if typed in _OPEN_SUFFIXES else name
        suffix = _written_suffix(typed, chosen_kind)
        try:
            packed = extract_assets(asset.source, [asset])
            written = write_asset(packed[0][1], base, SavePolicy.RENAME, suffix)
        except (ChumpError, OSError) as exc:
            self.status_message(f"Could not write {name}: {exc}")
            QMessageBox.warning(self, DISPLAY_NAME, f"Could not write the CDP file:\n{exc}")
            return
        self.status_message(f"Wrote {written}.")

    def _extract(self, assets: list[Asset]) -> None:
        """Ask for a folder, then write one CDP file per asset in it.

        Any file in that folder the run is about to replace is asked about
        first, one box per file, and Cancel stops the whole run.  Those answers
        are settled here, on the window's own thread, before the worker starts:
        a thread that is writing has no business asking a person anything.
        """
        if self._refuse_another_run():
            return
        directory = QFileDialog.getExistingDirectory(
            self, "Extract to a folder", self._last_folder()
        )
        if not directory:
            return

        style = NameStyle.from_settings(self.settings)
        answers = self._ask_about_existing(
            [target_path(export_name(asset, directory, style)) for asset in assets],
            Path(directory),
        )
        if answers is None:
            self.status_message("The extraction stopped.")
            return

        self.worker = worker = ExtractWorker(assets, directory, style, answers)
        worker.progressed.connect(self._extract_progress)
        worker.failed.connect(self.status_message)
        worker.completed.connect(lambda report: self._extract_done(report, directory))
        self._start_run(
            worker,
            len(assets),
            "extracting",
            f"Extracting {len(assets)} assets to {directory}...",
        )
        worker.start()

    # ------------------------------------------------------------------
    # packing: a run of assets written as one CDP
    # ------------------------------------------------------------------
    def _pack_these(self) -> None:
        """Write the assets asked about out into one CDP file.

        The item above it takes a pack apart into one file per asset; this one
        gathers the run into a single pack, which is what somebody putting a set
        of assets together for the game asks for.  It belongs to the listing's
        half of the menu and to the tree's root and pack branches: one asset
        picked out is one pack already, and "Extract as individual CDP..."
        already writes that file.
        """
        chosen = self._asked_many()
        if chosen:
            self._pack(chosen)

    def pack_all(self) -> None:
        """File menu: every opened asset, written into one CDP file."""
        assets = self._whole_listing("pack")
        if assets:
            self._pack(assets)

    def _pack(self, assets: list[Asset]) -> None:
        """Ask for one file, and write every one of these assets inside it.

        One name rather than a folder, so there is no run of files already in the
        way to ask about first: the dialog has asked about the one file it was
        answered with, and a name that is somehow still standing gets a number
        added, because a file asked for by name is a file that is wanted and
        nothing here quietly replaces what a person already has.

        The answer arrives in one go, which is also how a mistake arrives: a run
        that turns out to name one kuid twice - the same asset open in two packs
        - is refused by the packer before anything is written, and the box says
        which kuid.  One file is written either way, so this stays on the
        window's own thread: an extraction needs a thread because it writes a
        file per asset, and this writes one.
        """
        name, chosen_kind = QFileDialog.getSaveFileName(
            self, "Pack to CDP", self._pack_name_for(assets), _CDP_FILTER
        )
        if not name:
            return
        typed = Path(name).suffix.lower()
        base = name[: -len(typed)] if typed in _OPEN_SUFFIXES else name
        try:
            written = write_asset(
                pack_assets(assets), base, SavePolicy.RENAME, _written_suffix(typed, chosen_kind)
            )
        except (ChumpError, OSError) as exc:
            self.status_message(f"Could not write {name}: {exc}")
            QMessageBox.warning(self, DISPLAY_NAME, f"Could not write the CDP file:\n{exc}")
            return
        self.status_message(f"Wrote {written}.")

    def _pack_name_for(self, assets: list[Asset]) -> str:
        """The name the pack dialog starts with.

        Assets out of one file are offered that file's own name in that file's
        own folder, because the usual ask is "these few assets of this pack, as a
        pack of their own", and a name already standing there is answered by the
        ending a number, never by a replacement.  Assets from several files have
        no name of their own to take, so they are offered a plain one in the last
        folder that was worked in.  No ending is part of the answer:
        :func:`cdpexplorer.chump.write_asset` puts one on.
        """
        origins = {Path(asset.source) for asset in assets if asset.source}
        if len(origins) == 1:
            origin = origins.pop()
            return str(origin.parent / origin.stem)
        return str(Path(self._last_folder()) / "New pack")

    # ------------------------------------------------------------------
    # unpacking: the files an asset carries, as files of their own
    # ------------------------------------------------------------------
    def _unpack_these(self) -> None:
        """Write the files of what was asked about out as ordinary files.

        One file of an asset asks for the file to write it to, named for that
        file; a folder of an asset's files, an asset, a pack and the whole
        listing all ask for the folder to write into, and each asset gets a
        folder of its own in there, named by the settings' pattern.  Which of the
        two questions is asked follows the branch that was clicked, not the count
        by itself: a pack holding one asset is still asked about as a pack.
        """
        asked = self._clicked_unpack
        if asked is None:
            chosen = self._asked_many()
            if not chosen:
                return
            asked = _Unpack([UnpackRequest(asset) for asset in chosen])
        if asked.one_file:
            self._unpack_to_file(asked.requests[0])
        else:
            self._unpack(asked.requests)

    def unpack_all(self) -> None:
        """File menu: every opened asset's files, folders and all, into a folder.

        The hierarchy the packs hold is the hierarchy that comes out: a folder
        per asset, named as the settings name an extracted asset, with that
        asset's own folders inside it.  Which pack an asset came from is not part
        of the answer, so the same asset in two packs unpacks into one folder.
        """
        assets = self._whole_listing("unpack")
        if assets:
            self._unpack([UnpackRequest(asset) for asset in assets])

    def _unpack(self, requests: list[UnpackRequest]) -> None:
        """Ask for a folder, then write these files into it, one folder per asset.

        Any file in that folder this run is about to replace is asked about
        first, one box per file, and Cancel stops the whole run - the same rule
        as an extraction, because the same files are at stake.  Those answers are
        settled here, on the window's own thread, before the worker starts: a
        thread that is writing has no business asking a person anything.
        """
        if self._refuse_another_run():
            return
        directory = QFileDialog.getExistingDirectory(
            self, "Unpack files to a folder", self._last_folder()
        )
        if not directory:
            return

        style = NameStyle.from_settings(self.settings)
        as_text = self.settings.config_as_text
        planned = planned_files(requests, Path(directory), style, as_text)
        answers = self._ask_about_existing(planned, Path(directory))
        if answers is None:
            self.status_message("The unpacking stopped.")
            return

        self.worker = worker = UnpackWorker(requests, directory, style, answers, as_text)
        worker.progressed.connect(self._unpack_progress)
        worker.failed.connect(self.status_message)
        worker.completed.connect(lambda report: self._unpack_done(report, directory))
        self._start_run(
            worker,
            len(planned),
            "unpacking",
            f"Unpacking {len(planned)} files to {directory}...",
        )
        worker.start()

    def _unpack_to_file(self, request: UnpackRequest) -> None:
        """Ask for one file and write this one file of an asset into it.

        The name the dialog starts with is the file's own name, since that is the
        name the click was made on.  Whatever the dialog is answered with is the
        name written, ending and all: an unpacked texture is a ``.tga``, a mesh is
        a ``.im``, and the program has no opinion about either.  A file already
        standing at that name is asked about, and "No" keeps it - the name was
        typed rather than chosen out of a folder, so a second file beside it with
        a number on it is not what "No" means.
        """
        suggested = str(Path(self._last_folder()) / Path(request.within).name)
        name, _ = QFileDialog.getSaveFileName(self, "Unpack file", suggested, "All files (*)")
        if not name:
            return
        target = Path(name)
        policy = SavePolicy.SKIP
        if not target.exists() or self._ask_overwrite(target.name) == QMessageBox.StandardButton.Yes:
            policy = SavePolicy.OVERWRITE

        try:
            written = unpack_file(request, target, policy)
        except (ChumpError, LzssError, OSError) as exc:
            self.status_message(f"Could not write {name}: {exc}")
            QMessageBox.warning(self, DISPLAY_NAME, f"Could not write the file:\n{exc}")
            return
        if written is None:
            self.status_message(f"Left {name} as it was.")
        else:
            self.status_message(f"Wrote {written}.")

    # ------------------------------------------------------------------
    # the files the folder already holds
    # ------------------------------------------------------------------
    def _ask_about_existing(
        self, targets: list[Path], base: Path | None = None
    ) -> dict[Path, SavePolicy] | None:
        """Ask about every file in ``targets`` that is already there.

        The names come from the same pattern the run will write by - the
        extraction's :func:`~cdpexplorer.chump.write_asset` naming, or
        :func:`cdpexplorer.unpack.planned_files` for an unpacking - so the file
        asked about is the file that would be written.  Nothing is asked about a
        name that is free, which is the usual case and why the questions are
        worked out here rather than written into every branch of the write.

        ``base`` is the folder the run writes under.  A run that puts every file
        in that one folder can name a file by its name, which is what the box
        does; an unpacking spreads the files over a folder per asset, where two
        assets can both hold a ``black.tga``, and then the question has to say
        which one by the path inside that folder.

        Returns what to do with each file that was there, or None when the run
        was cancelled: Cancel means nothing is written, not even the files whose
        names were free, because the person has said they do not want this run.
        """
        wanted: list[Path] = []
        asked: set[Path] = set()
        for target in targets:
            if target not in asked and target.exists():
                asked.add(target)
                wanted.append(target)

        multiple = len(wanted) > 1
        mode = "ask"
        answers: dict[Path, SavePolicy] = {}
        for target in wanted:
            choice = self._overwrite_choice(name_under(target, base), multiple, mode)
            if choice == "cancel":
                return None
            if choice in ("all", "none"):
                mode = choice
            answers[target] = (
                SavePolicy.OVERWRITE if choice in ("yes", "all") else SavePolicy.SKIP
            )
        return answers

    def _overwrite_choice(self, name: str, multiple: bool, mode: str) -> str:
        """Decide about one file of a run, named ``name`` for the box.

        ``mode`` carries a previous Yes or No to All (``"all"``/``"none"``);
        otherwise the person is asked.  Returns ``"yes"`` (replace this one),
        ``"no"`` (leave this one), ``"all"``/``"none"`` (the new standing answer
        for the rest of the run) or ``"cancel"`` (stop the run).
        """
        if mode == "all":
            return "yes"
        if mode == "none":
            return "no"
        return self._OVERWRITE_ANSWERS[self._ask_overwrite(name, multiple)]

    #: what each button of the overwrite box means
    _OVERWRITE_ANSWERS = {
        QMessageBox.StandardButton.Yes: "yes",
        QMessageBox.StandardButton.No: "no",
        QMessageBox.StandardButton.YesAll: "all",
        QMessageBox.StandardButton.NoAll: "none",
        QMessageBox.StandardButton.Cancel: "cancel",
    }

    def _ask_overwrite(self, name: str, multiple: bool = False):
        """Ask whether ``name``, which is already there, may be overwritten.

        A plain Yes/No box by default; when the run would replace several files
        the box also offers Yes to All, No to All and Cancel, so one click can
        settle the rest of them rather than asking each time.  The name on its
        own is the message: the folder was just chosen, and a full path across
        two lines is what a person has to read rather than recognise.

        "No" is the button that is already picked, so closing the box with
        Enter or Esc keeps the file that is there.
        """
        box = QMessageBox(self)
        box.setWindowTitle("Already exists")
        box.setText(f"{name} already exists.\nOverwrite it?")
        box.setIcon(QMessageBox.Icon.Question)
        buttons = QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        if multiple:
            buttons |= (
                QMessageBox.StandardButton.YesAll
                | QMessageBox.StandardButton.NoAll
                | QMessageBox.StandardButton.Cancel
            )
        box.setStandardButtons(buttons)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        return box.exec()

    def _extract_progress(self, done: int, total: int) -> None:
        self.progress.setValue(done)
        self.status_message(f"Extracting {done} of {total}...")

    def _extract_done(self, report, directory: str) -> None:
        if report is None:
            self.status_message("The extraction stopped.")
            return
        where = f"Files are in {directory}."
        said = f"{report.summary}. {where}"
        self.status_message(f"Stopped: {said}" if report.stopped else said)
        if report.problems:
            lines = [message for _, message in report.problems]
            self._warn_lines("Some assets could not be written:", lines)

    def _unpack_progress(self, done: int, total: int) -> None:
        """The bar along, counting files rather than assets.

        The bar was set up with the count of files the listing's names promised;
        what the pack actually holds wins when the two disagree, which is what
        keeps a run from finishing at three quarters of the bar.
        """
        if self.progress.maximum() != total:
            self.progress.setMaximum(total)
        self.progress.setValue(done)
        self.status_message(f"Unpacking {done} of {total} files...")

    def _unpack_done(self, report, directory: str) -> None:
        if report is None:
            self.status_message("The unpacking stopped.")
            return
        where = f"Files are in {directory}."
        said = f"{report.summary}. {where}"
        self.status_message(f"Stopped: {said}" if report.stopped else said)
        if report.problems:
            lines = [message for _, message in report.problems]
            self._warn_lines("Some files could not be written:", lines)

    def _name_without_suffix(self, asset: Asset) -> str:
        """What one asset would be called in a folder, without its .cdp."""
        style = NameStyle.from_settings(self.settings)
        folder = Path(asset.source).parent if asset.source else Path.home()
        return export_name(asset, folder, style).name

    # ------------------------------------------------------------------
    # who made what: asking Auran for the account names
    # ------------------------------------------------------------------
    def _ask_about_author_names(self) -> None:
        """Ask, once, whether this program may ask Auran whose ids these are.

        Only a settings file that says nothing about the setting brings the box up:
        no file at all, an empty one, or one written by a build that had no such
        setting.  The answer - either one, and closing the box counts as no - is
        written down there and then, so the question is asked once and the box
        never comes back by itself.  It is asked here, before the files named on
        the command line are read, because a pack opened straight away is a pack
        whose ids could otherwise be asked about before anybody was asked.
        """
        if self.settings.remembers("resolve_authors"):
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Privacy notice")
        box.setText(
            "This application can connect to Auran's servers to resolve numerical "
            "user IDs to Author usernames.\n\n"
            "In this process, no data is sent to Auran except for the user IDs "
            "found in the opened files, anonymously.\n\n"
            "The user IDs are locally cached, so the query is done only the first "
            "time a missing user ID is encountered.\n\n"
            "Do you agree to turn this feature on?\n"
            "This setting can be changed later from Edit -> Settings)"
        )
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.Yes)
        self.settings.resolve_authors = box.exec() == QMessageBox.StandardButton.Yes

    def _name_assets(self, assets: list[Asset]) -> None:
        """Give a file's assets any author name the cache already knows.

        Done as they come in rather than after the run, so a pack whose author was
        seen in an earlier session is listed with a name on the first draw and
        never asked about again.
        """
        if not self.settings.resolve_authors:
            return
        for asset in assets:
            asset.author_name = self.authors.name(asset.kuid.user_id)

    def _start_author_lookup(self) -> None:
        """Fill the Author column with account names, a few at a time.

        Nothing happens when the setting is off, and nothing is asked for an id
        the cache already knows, an id this session already asked about, or one
        of the ids that were never accounts - so opening ten packs after the
        first one costs no requests at all.  The run sits in the background: it
        does not take over the bar and Cancel button in the status line, because
        opening a pack and extracting one are the runs a person might want to
        stop, and those two keep the bar to themselves.
        """
        if not self.settings.resolve_authors:
            return
        wanted = {
            asset.kuid.user_id
            for asset in self.table.assets
            if not asset.author_name and not reserved_name(asset.kuid.user_id)
        }
        if self.author_worker is not None and self.author_worker.isRunning():
            # a run is already asking; what these files add is asked when that
            # one is through, so no id is ever asked about twice at once
            self._pending_ids.update(wanted)
            return
        ids = (wanted | self._pending_ids) - self._asked_ids
        self._pending_ids.clear()
        if not ids:
            return
        self._asked_ids.update(ids)
        worker = AuthorWorker(sorted(ids))
        worker.resolved.connect(self._author_answered)
        worker.unknown.connect(self._author_not_known)
        worker.failed.connect(self._author_failed)
        worker.progressed.connect(self._author_progress)
        worker.completed.connect(self._authors_finished)
        self.author_worker = worker
        worker.start()

    def _author_answered(self, user_id: int, name: str, profile_id: int) -> None:
        """One id the server knows: write it down, then use it.

        Written to the table as it arrives rather than when the run is through,
        because a program that is closed, or stops, halfway along a run of a
        hundred ids has still paid for the names it already asked for.
        """
        self.authors.add(user_id, name, profile_id)
        self.authors.save()
        self.table.set_author_names({user_id: name})

    def _author_not_known(self, user_id: int) -> None:
        """One id the server has no account for: the column keeps its number."""
        self._author_says(f"Auran has no account for #{user_id}")

    def _author_failed(self, user_id: int, why: str) -> None:
        """One request that never got an answer, which says nothing about the
        account: the number stays, and the id is free to be asked again."""
        self._asked_ids.discard(user_id)
        self._author_why = why
        self._author_says(f"Could not ask about #{user_id}: {why}")

    def _author_progress(self, done: int, total: int) -> None:
        """That the asking is going, and how far through it it is."""
        self._author_says(f"{self._RUN_NAMES['looking up']} ({done} of {total})")

    def _author_says(self, text: str) -> None:
        """Say something about the names, when the status line is not busy.

        The status line belongs to the run in front of the person - files being
        read in, or assets being written out.  The names are asked in the
        background, so they wait their turn rather than talk over a run.
        """
        if not self.run_kind:
            self.status_message(text)

    def _authors_finished(self, found: int, missing: int, failed: int, stopped: bool) -> None:
        """What the asking came to, and then anything heard while it was going."""
        if self.authors.broken:
            self._author_says(self.authors.broken)
        elif failed and not found:
            # nothing came back at all, which is a story about the connection
            # rather than about the accounts
            self._author_says(f"Nothing could be asked about the authors: {self._author_why}")
        elif found or failed:
            self._author_says(
                f"{found} author name{'s' if found != 1 else ''} found"
                + (f", {missing} unknown" if missing else "")
                + (f", {failed} not answered" if failed else "")
                + "."
            )
        if self._pending_ids:
            self._start_author_lookup()

    def _apply_author_names(self) -> None:
        """Show every name the table already knows, without asking anything."""
        names = {}
        for asset in self.table.assets:
            name = self.authors.name(asset.kuid.user_id)
            if name:
                names[asset.kuid.user_id] = name
        self.table.set_author_names(names)

    def _stop_author_lookup(self) -> None:
        """Stop asking: the setting has gone off or the table has been emptied."""
        if self.author_worker is not None and self.author_worker.isRunning():
            self.author_worker.stop()
            self.author_worker.wait(3000)
        self._pending_ids.clear()

    # ------------------------------------------------------------------
    # settings and about
    # ------------------------------------------------------------------
    def open_settings(self) -> None:
        box = SettingsDialog(self.settings, self, self.authors)
        resolving_before = self.settings.resolve_authors
        known_before = len(self.authors)
        box.exec()
        if self.settings.resolve_authors != resolving_before:
            if self.settings.resolve_authors:
                self.authors.load()
                self._asked_ids.clear()
                self._apply_author_names()
                self._start_author_lookup()
            else:
                self._stop_author_lookup()
                self.table.forget_author_names()
        elif len(self.authors) < known_before:
            # the cache was emptied, so the names on show are wrong now and
            # every id in the listing is worth asking about again
            self._asked_ids.clear()
            self.table.forget_author_names()
            self._start_author_lookup()

    def show_statistics(self) -> None:
        """Tools menu: graph every asset that is open, whichever rows are hidden."""
        assets = self._whole_listing("show statistics for")
        if not assets:
            return
        if self.statistics is not None:
            self.statistics.close()
            self.statistics = None
        box = StatisticsDialog(list(assets), self, self._last_folder())
        box.filter_requested.connect(self._filter_by_statistic)
        box.finished.connect(self._statistics_finished)
        self.statistics = box
        # modeless: the listing stays usable while the graphs are open
        box.show()
        box.raise_()
        box.activateWindow()

    def find_duplicate_assets(self) -> None:
        """Tools menu: list every asset whose kuid another open asset uses."""
        self._list_repeats(
            DUPLICATE_BY_KUID,
            "find duplicates among",
            "Showing {} assets with duplicate kuids.",
            "No duplicate kuids found.",
        )

    def find_multiple_versions(self) -> None:
        """Tools menu: list every asset open in more than one version.

        A class of kuid is one asset with its version number taken off, so
        `<kuid:123:1234>` beside `<kuid2:123:1234:2>`, or `<kuid2:333:444:6>`
        beside `<kuid:333:444:127>`, is one asset with several versions.  Two
        copies of one version are not: the first command lists those.
        """
        self._list_repeats(
            DUPLICATE_BY_VERSIONS,
            "find versions among",
            "Showing {} assets with more than one version.",
            "No assets with multiple versions found.",
        )

    def find_conflicting_assets(self) -> None:
        """Tools menu: list every kuid whose open copies are not the same asset.

        Two assets with the one kuid are meant to be one asset, so the rest of
        the row has to agree: another username, kind, class, build, region, era
        or description means the packs do not hold the same thing after all,
        however they spell its identity.  Every copy of such a kuid is listed,
        the agreeing ones with the disagreeing, so the two can be compared.
        """
        self._list_repeats(
            DUPLICATE_BY_CONFLICT,
            "find conflicts among",
            "Showing {} assets with conflicting copies.",
            "No conflicting assets found.",
        )

    def _list_repeats(
        self, by: str, asking: str, shown_saying: str, none_saying: str
    ) -> None:
        """Tools menu: list the open assets that come more than once.

        ``by`` says what makes an asset come more than once - one kuid two
        assets use, one class of kuid met in two versions, or one kuid whose
        copies describe the asset differently - and the two sentences are what
        the status bar says when rows were found and when they were not.  The
        listing is put in kuid order for all three, which stands each pair, or
        each run of versions, or each set of disagreeing copies, next to the
        next.
        """
        if not self._whole_listing(asking):
            return
        self._pick_every_opened_file()
        shown = self.filter_bar.filter_duplicates(by)
        self.table.sort_by_kuid()
        self.show_count()
        self.status_message(shown_saying.format(shown) if shown else none_saying)

    def _pick_every_opened_file(self) -> None:
        """Put the tree back on its root, so every opened pack is in view."""
        root = self.file_tree.topLevelItem(0)
        if root is not None:
            self.file_tree.setCurrentItem(root)
            self.file_tree.scrollToItem(root)
        self._show_file("")

    def _filter_by_statistic(self, title: str, label: str) -> None:
        """A double-clicked Statistics bar narrows the listing to its assets."""
        self._pick_every_opened_file()
        column = title.removeprefix("By ")
        self.filter_bar.filter_property(
            column,
            label,
            lambda asset: asset_matches(title, label, asset),
        )
        self.status_message(f"Showing assets whose {column.lower()} is {label}.")

    def _statistics_finished(self, _result: int) -> None:
        """Forget the Statistics window once it has been closed."""
        self.statistics = None

    def show_about(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle(ABOUT_TITLE)
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(about_html())
        icon = window_icon()
        if icon:
            box.setIconPixmap(icon.pixmap(64, 64))
        box.exec()

    # ------------------------------------------------------------------
    # drag and drop
    # ------------------------------------------------------------------
    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if _dropped_files(event):
            self.status_message(DROP_HINT)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt's name
        paths = _dropped_files(event)
        if paths:
            event.acceptProposedAction()
            self.open_paths(paths)

    # ------------------------------------------------------------------
    # the small things
    # ------------------------------------------------------------------
    def _reveal_in_tree(self, index) -> None:
        """Double click on a row: the tree opens down to that asset.

        The row has already said which asset is meant, and a second click on
        it asks what the asset holds - which is the tree's question, not the
        extraction dialog's.  So the branch is unfolded, its folders with it,
        and picked out; nothing is written and no name is asked for.
        """
        asset = self.table.asset_at(index.row())
        if asset is not None:
            self.file_tree.reveal_asset(asset)

    def _show_file(self, source: str) -> None:
        """Narrow the listing to one pack, or to every pack when it is empty.

        The tree asked: picking a file, an asset, a folder or one file inside
        an asset all say "this pack", and picking the root says "them all".
        Only the listing's own filter is touched, never the box above it, so
        a filter written there stays exactly as it was written.
        """
        self.table.set_file_filter(source)
        self.show_count()
        if source:
            self.status_message(f"Showing only the assets from {Path(source).name}.")
        else:
            self.status_message("Showing all opened files.")

    def status_message(self, text: str) -> None:
        self.lbl_status.setText(text)

    def show_count(self) -> None:
        shown = sum(1 for row in range(self.table.rowCount()) if not self.table.isRowHidden(row))
        total = self.table.rowCount()
        self.lbl_count.setText(f"{shown} of {total} assets." if shown != total else f"{total} assets.")

    def _last_folder(self) -> str:
        """The folder of the most recently opened file, or the home folder."""
        for asset in reversed(self.table.assets):
            if asset.source and asset.source.parent:
                return str(asset.source.parent)
        return str(Path.home())


def _rows_of(assets: list[Asset]) -> str:
    """The assets as CSV rows: no header row, and no line at the end."""
    return export.detail_rows_text(assets, header=False).rstrip("\r\n")


def _asset_branch_of(item) -> QTreeWidgetItem | None:
    """The nearest branch at or above ``item`` that stands for one asset.

    Down among an asset's files and folders the branch itself holds no kuid, but
    the asset it hangs under is the one the listing has a row for, and that is the
    asset a click on one of those files is about.
    """
    while item is not None:
        if item.data(0, ASSET_KUID_ROLE) is not None:
            return item
        item = item.parent()
    return None


def _file_of_branch(item) -> str:
    """The file a branch of the tree hangs under, as the listing spells it.

    Empty when nothing above it names a file - the root, or a tree built by hand
    - which leaves a kuid to answer on its own.  The name matters the moment two
    open packs hold the same kuid: the branch says which of the two a click on
    that kuid was about.
    """
    parent = item.parent()
    while parent is not None:
        source = parent.data(0, FILE_SOURCE_ROLE)
        if source is not None:
            return str(source)
        parent = parent.parent()
    return ""


def _within_asset(item) -> tuple[str, bool]:
    """One of an asset's own files or folders: its path inside the asset, and
    whether it is a folder.

    Empty for every branch that is not one of them - the root, a pack, an asset's
    kuid.  Both answers matter: the path says what to write, and a single file is
    asked about by name where a folder is asked about by folder.
    """
    folder = item.data(0, ASSET_FOLDER_ROLE)
    if folder is not None:
        return str(folder), True
    path = item.data(0, ASSET_FILE_ROLE)
    if path is not None:
        return str(path), False
    return "", False


def name_under(target: Path, base: Path | None) -> str:
    """``target`` spelled the way the overwrite box should spell it.

    Inside ``base`` when there is one and the file really does sit under it: an
    unpacking writes a folder per asset, and two assets can each carry a file of
    the same name, so a bare name would be the same sentence about two different
    files.  Anything else - no folder given, or a path outside it - is named by
    its own name, which is all a person needs when they chose that name themselves.
    """
    if base is None:
        return target.name
    try:
        return str(target.relative_to(base))
    except ValueError:
        return target.name


def _dropped_files(event) -> list[str]:
    """The dropped things that are pack files, or nothing at all.

    A window that accepts a drop of, say, a folder would then have to say what
    it does with one, so anything that is not a .cdp, a .cdp2, a .chump or a
    .cmpa is left for whatever is behind the window to deal with.
    """
    data = event.mimeData()
    if not data.hasUrls():
        return []
    paths = []
    for url in data.urls():
        if not url.isLocalFile():
            continue
        local = Path(url.toLocalFile())
        if local.suffix.lower() in _OPEN_SUFFIXES:
            paths.append(str(local))
    return paths

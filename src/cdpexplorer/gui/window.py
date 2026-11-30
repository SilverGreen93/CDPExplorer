"""The window: menus on top, the file tree on the left, the filtered listing on
the right, a status line below.

The window holds no parsing of its own - :mod:`cdpexplorer.chump` reads a CDP
file and :mod:`.table` shows what came back.  What lives here is the ordering
of the commands, the two dialogs, and the small decisions about when to bother
a person with a question: opening a file never asks for confirmation, extracting
always says where the files went.

Files are read as they are dropped or added, and the listing grows; "Close all"
empties it.  Nothing is written anywhere without being asked for.

A right click asks the same questions as the Asset menu, about the thing under
the cursor: one asset gets its own items, a pack or several rows get the
listing items, and both get an extraction.  The last six files sit under
"File > Open" as a way back to them, which is what makes "and the other one in
that folder too" one click instead of a trip back through the folder.
"""

from __future__ import annotations

import os
from pathlib import Path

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
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from .. import export
from ..asset import Asset
from ..chump import ChumpError, SavePolicy, extract_assets, read_assets, write_asset
from ..export import write_csv
from ..filenames import NameStyle, export_name
from ..settings import Settings
from .about import ABOUT_TITLE, about_html
from .extract import ExtractWorker
from .filter import FilterBar
from .resources import APP_TITLE, DISPLAY_NAME, DROP_HINT, window_icon
from .settings_dialog import SettingsDialog
from .table import AssetTable
from .tree import ASSET_KUID_ROLE, FILE_SOURCE_ROLE, FileTree, TreeFilterBar

__all__ = ["CdpWindow"]

#: the extensions the window reads: what a drop must be, and what the open
#: dialog's "all supported" entry offers
_OPEN_SUFFIXES = (".cdp", ".chump")

#: what the file dialog offers.  Both kinds at once comes first, because that
#: is what the eyes want when the question is "which pack is in this folder";
#: the two kinds on their own follow for a folder full of one or the other.
#: Inside one entry Qt wants the patterns space separated - the semicolons are
#: what split the entries apart, doubled so they are not read as a pattern.
_FILE_FILTER = (
    "All supported files (" + " ".join(f"*{suffix}" for suffix in _OPEN_SUFFIXES) + ")"
    ";;Trainz CDP files (*.cdp)"
    ";;Chump files (*.chump)"
    ";;All files (*)"
)

#: what the two save dialogs offer, so a listing is not written to a name a
#: spreadsheet would not open
_TXT_FILTER = "Text files (*.txt);;All files (*)"
_CSV_FILTER = "CSV files (*.csv);;All files (*)"

#: how many files "File > Open" keeps to pick from
_MAX_RECENT = 6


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

        #: the files read this session, oldest first, for the "File > Open"
        #: list; a path drops out as soon as its file is gone from disk
        self.opened: list[Path] = []

        self.table = AssetTable()
        # the filter box sits right above the listing, so what it holds is
        # always what the listing below is showing
        listing = QWidget()
        box = QVBoxLayout(listing)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        self.filter_bar = FilterBar(self.table, listing)
        self.filter_bar.refiltered.connect(self.show_count)
        # the row the cursor is on says which entry of "File > Open" is the
        # one on screen, in both halves of the window
        self.filter_bar.marked.connect(self._set_open_entry)
        box.addWidget(self.filter_bar)
        box.addWidget(self.table)

        # the tree of opened files stands to the left of the filter and the
        # listing, on a splitter of its own so a person can widen it when an
        # asset holds a folder called "block2-block5_a.texture.txt"
        self.file_tree = FileTree()
        self.file_tree.file_chosen.connect(self._show_file)
        self.file_tree.asset_chosen.connect(
            lambda kuid: self.table.select_asset(kuid)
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
        self.table.doubleClicked.connect(lambda _: self.extract_selected())

        # a right click asks the same questions as the Asset menu, about the
        # thing under the cursor: one asset, or a whole pack
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_menu)
        self.file_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.file_tree.customContextMenuRequested.connect(self._tree_menu)

        self.worker: ExtractWorker | None = None
        self._build_menus()
        self._build_open_menu()
        self._build_status_bar()
        self._restore_size()

        if self.settings.broken:
            self.status_message(self.settings.broken)
        else:
            self.status_message("Add a CDP file, or drop one here.")

        for path in paths or []:
            self.open_path(path)

    # ------------------------------------------------------------------
    # the chrome
    # ------------------------------------------------------------------
    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        # the "O" of the File menu belongs to the list of opened files, so the
        # dialog item keeps its own letter on the word "file"
        self._add(file_menu, "Open &file...", QKeySequence.StandardKey.Open, self.add_files)
        #: where "File > Open" keeps the files this window has read
        self.open_menu = file_menu.addMenu("&Open")
        self.open_menu.menuAction().setVisible(False)
        self._add(file_menu, "Export as &CSV...", "Ctrl+E", self.export_csv)
        file_menu.addSeparator()
        self._add(file_menu, "&Close all", "Ctrl+W", self.close_all)
        self._add(file_menu, "E&xit", QKeySequence.StandardKey.Quit, self.close)

        edit_menu = self.menuBar().addMenu("&Edit")
        self._add(edit_menu, "Copy &KUID list", "Ctrl+K", self.copy_kuid_list)
        self._add(edit_menu, "Copy asset &list", "Ctrl+L", self.copy_asset_list)
        edit_menu.addSeparator()
        self._add(edit_menu, "Setting&s...", "Ctrl+,", self.open_settings)

        asset_menu = self.menuBar().addMenu("&Asset")
        self._add(asset_menu, "Copy &KUID", "Ctrl+C", self.copy_kuid)
        self._add(asset_menu, "Copy asset &info", "Ctrl+I", self.copy_asset_info)
        asset_menu.addSeparator()
        self._add(asset_menu, "E&xtract as CDP...", "Ctrl+X", self.extract_selected)
        self._add(asset_menu, "Extract &all as CDP...", "Ctrl+A", self.extract_all)

        help_menu = self.menuBar().addMenu("&Help")
        self._add(help_menu, "&About...", None, self.show_about)

    def _build_open_menu(self) -> None:
        """Six items for the files read lately, and a way to empty the list."""
        self.open_actions: list[QAction] = []
        for _ in range(_MAX_RECENT):
            action = QAction(self)
            action.triggered.connect(lambda _checked=False, entry=None: self._open_entry(entry))
            self.open_menu.addAction(action)
            self.open_actions.append(action)
        self.open_menu.addSeparator()
        self._add(self.open_menu, "Clear the list", None, self._forget_opened)

    def _add(self, menu, text: str, shortcut, slot) -> QAction:
        """One menu item, with its shortcut if it has one."""
        action = QAction(text, self)
        if shortcut:
            action.setShortcut(shortcut)
        action.triggered.connect(slot)
        menu.addAction(action)
        return action

    def _build_status_bar(self) -> None:
        bar = self.statusBar()
        self.lbl_status = QLabel(self.settings.broken or "Ready.")
        self.lbl_count = QLabel("0 assets.")
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(160)
        self.progress.setVisible(False)
        bar.addWidget(self.lbl_status, 1)
        bar.addPermanentWidget(self.progress)
        bar.addPermanentWidget(self.lbl_count)

    def _restore_size(self) -> None:
        """Open as big as the window was when it was last closed."""
        width = int(self.settings.get("window_width", 0, as_=int) or 0)
        height = int(self.settings.get("window_height", 0, as_=int) or 0)
        if width > 100 and height > 100:
            self.resize(width, height)
        else:
            self.resize(900, 520)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        """Remember the size before the window goes away."""
        self.settings.set("window_width", self.width())
        self.settings.set("window_height", self.height())
        if self.worker is not None and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait(3000)
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # reading files
    # ------------------------------------------------------------------
    def add_files(self) -> None:
        """Ask for packs and list their assets below the ones on screen."""
        names, _ = QFileDialog.getOpenFileNames(
            self, "Open file", self._last_folder(), _FILE_FILTER
        )
        if names:
            self.open_paths(names)

    def open_paths(self, paths: list[str]) -> None:
        for path in paths:
            self.open_path(path)

    def open_path(self, path: str) -> bool:
        """List one file's assets; says why in the status bar when it cannot."""
        try:
            assets = read_assets(path)
        except ChumpError as exc:
            self._open_failed(path, str(exc))
            return False
        self.table.add_assets(assets)
        # a file just opened is a file the eyes want to see, so the listing
        # stops showing only the pack the tree had picked; the box above the
        # listing keeps whatever it holds
        self.table.set_file_filter("")
        self.file_tree.set_assets(self.table.assets)
        self.show_count()
        self._remember_opened(path)
        self.status_message(f"{len(assets)} assets from {Path(path).name}.")
        return True

    def _remember_opened(self, path: str | Path) -> None:
        """Put the file at the top of "File > Open"."""
        full = Path(path)
        if full in self.opened:
            self.opened.remove(full)
        self.opened.append(full)
        while len(self.opened) > _MAX_RECENT:
            self.opened.pop(0)
        self._show_open_list()

    def _forget_opened(self) -> None:
        """Empty the list; the listing on screen is left where it is."""
        self.opened.clear()
        self._show_open_list()

    def _show_open_list(self) -> None:
        """Fill the six items with what is still on disk, newest first."""
        self.opened = [path for path in self.opened if path.is_file()]
        for position, action in enumerate(self.open_actions):
            if position < len(self.opened):
                path = self.opened[-1 - position]
                action.setText(path.name)
                action.setToolTip(str(path))
                action.setData(_open_entry(path))
                action.setVisible(True)
            else:
                action.setText("")
                action.setToolTip("")
                action.setData(None)
                action.setCheckable(False)
                action.setVisible(False)
        self.open_menu.menuAction().setVisible(bool(self.opened))
        self._set_open_entry(None)

    def _open_menu_entries(self) -> list[tuple[str, str]]:
        """What the list shows right now: a name and a full path, newest first.

        Read off the items rather than off :attr:`opened`, because the items
        are what a person sees and what a click hands back.
        """
        return [
            (action.text(), action.toolTip())
            for action in self.open_actions
            if action.text()
        ]

    def _file_was_opened(self, path: str | Path) -> bool:
        """Is this a file whose rows are already on screen?"""
        return any(str(asset.source) == str(path) for asset in self.table.assets)

    def _set_open_entry(self, path: str | Path | None) -> None:
        """Tick the entry for the file whose rows the listing is showing.

        Nothing is ticked when the listing holds several packs at once, or
        holds a file that was never opened by hand - one read at startup, or
        one whose rows have all been filtered out of sight.
        """
        chosen = None if path is None else str(path)
        for action in self.open_actions:
            if not action.text():
                continue
            entry = action.data()
            action.setCheckable(entry is not None and str(entry[1]) == chosen)
            if action.isCheckable():
                action.setChecked(chosen is not None)

    def _open_entry(self, entry) -> None:
        """One entry of "File > Open" was clicked."""
        if entry is None:
            return
        name, full = entry
        if self._file_was_opened(full):
            self._show_file(full)
            return
        if self.open_path(full):
            self.status_message(f"{name} was already listed and opened again.")

    def _open_failed(self, path: str, why: str) -> None:
        """Say what could not be read, and take the file out of the list."""
        self.status_message(why)
        QMessageBox.warning(self, DISPLAY_NAME, why)
        full = Path(path)
        if not full.is_file() and full in self.opened:
            self.opened.remove(full)
            self._show_open_list()

    def close_all(self) -> None:
        """Empty the listing.

        "File > Open" keeps the files that were read: a listing cleared to make
        room for something else is no reason to forget where they were.  The
        "Clear the list" item at the bottom of it does that, and a file that has
        gone off disk leaves on its own.
        """
        self.table.clear_assets()
        self.file_tree.set_assets([])
        self.show_count()
        self.status_message("Closed.")

    # ------------------------------------------------------------------
    # taking things away
    # ------------------------------------------------------------------
    def export_csv(self) -> None:
        """Write the whole listing, every pack, as a CSV file.

        The whole nine columns, Filename included: a listing saved to disk has
        no file tree beside it to say which pack a row came from.  The menu's
        "Export Asset details" writes the eight the grid shows, because that
        one is asked about rows that are sitting under their file's branch.
        """
        if not self.table.assets:
            self.status_message("There is nothing to export.")
            return
        suggested = Path(self._last_folder()) / "assets.csv"
        name, _ = QFileDialog.getSaveFileName(
            self, "Export as CSV", str(suggested), _CSV_FILTER
        )
        if not name:
            return
        try:
            write_csv(name, self.table.assets)
        except OSError as exc:
            self.status_message(f"Could not write {name}: {exc}")
            QMessageBox.warning(self, DISPLAY_NAME, f"Could not write the CSV file:\n{exc}")
            return
        self.status_message(f"Wrote {name}.")

    def copy_kuid_list(self) -> None:
        """Put every kuid on the clipboard, separated by commas."""
        self._copy(self.table.kuid_list(), "kuid list")

    def copy_asset_list(self) -> None:
        """Put one line per asset on the clipboard: kuid and name."""
        self._copy(self.table.asset_list(), "asset list")

    def copy_kuid(self) -> None:
        """Put the current asset's kuid on the clipboard."""
        asset = self.table.current_asset()
        if asset is None:
            self.status_message("No asset is selected.")
            return
        self._copy(asset.kuid_text, "kuid")

    def copy_asset_info(self) -> None:
        """Put the current asset's details on the clipboard, one per line."""
        asset = self.table.current_asset()
        if asset is None:
            self.status_message("No asset is selected.")
            return
        self._copy(self.table.asset_info(asset), "asset info")

    def _copy(self, text: str, what: str) -> None:
        QApplication.clipboard().setText(text)
        self.status_message(f"Copied the {what} to the clipboard.")

    # ------------------------------------------------------------------
    # writing a listing out
    # ------------------------------------------------------------------
    def _export_kuids(self, assets: list[Asset]) -> None:
        """Ask for a .txt file and write every kuid into it, one after another."""
        self._export("Export KUID list...", "kuids.txt", _TXT_FILTER, export.kuid_list_text(assets))

    def _export_names(self, assets: list[Asset]) -> None:
        """Ask for a .txt file and write one line per asset into it."""
        self._export("Export Asset list...", "assets.txt", _TXT_FILTER, export.asset_list_text(assets))

    def _export_rows(self, assets: list[Asset]) -> None:
        """Ask for a .csv file and write the rows with a header row above them.

        The grid's eight columns, because this is asked about rows that are
        sitting under their file's branch.  The File menu's Export as CSV writes
        all nine, Filename included: a whole listing saved to disk has no tree
        beside it to say where a row came from.
        """
        self._export(
            "Export Asset details",
            "assets.csv",
            _CSV_FILTER,
            export.csv_rows_text(assets, header=True),
        )

    def _export(self, title: str, stem: str, file_filter: str, text: str) -> None:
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
        asset of its own, which is what a click on one of an asset's files or
        folders amounts to.
        """
        item = self.file_tree.itemAt(where)
        assets = self._assets_under(item) if item is not None else []
        if not assets:
            return
        self.file_tree.setCurrentItem(item)
        self._show_menu(assets, self.file_tree.viewport().mapToGlobal(where))

    def _asked_about(self) -> list[Asset]:
        """What a right click in the listing asked about.

        A drag across several rows is what makes a list, so several selected
        rows ask for the listing's menu and one row asks for the single-asset
        menu.  A row tucked out of sight by a filter is not selected, which is
        right: the menu works on what the eyes can see.
        """
        chosen = self.table.selected_assets()
        if len(chosen) > 1:
            return chosen
        current = self.table.current_asset()
        return [current] if current is not None else chosen

    def _assets_under(self, item) -> list[Asset]:
        """The listing rows a branch stands for, or nothing when it stands for none.

        Three branches answer: the root is every opened file, a file branch is
        that file's assets, and a kuid branch is that one asset.  What hangs
        under a kuid - the folders and files the asset carries - is part of an
        asset and never an asset of its own, so there is nothing to copy or
        write about one of them alone, and an empty answer says "no menu here".
        """
        if item is self.file_tree.topLevelItem(0):
            return self.table.assets
        source = item.data(0, FILE_SOURCE_ROLE)
        if source is not None:
            return self._assets_from_file(item)
        kuid = item.data(0, ASSET_KUID_ROLE)
        if kuid is None:
            return []
        row = self.table.row_for_kuid(str(kuid))
        asset = self.table.asset_at(row) if row >= 0 else None
        return [asset] if asset is not None else []

    def _assets_from_file(self, item) -> list[Asset]:
        """The rows that came from the file a branch of the tree stands for."""
        source = item.data(0, FILE_SOURCE_ROLE)
        if source is None:
            return []
        return [asset for asset in self.table.assets if str(asset.source) == str(source)]

    def _show_menu(self, assets: list[Asset], at: QPoint) -> None:
        """Build the menu for one asset or for a list of them, and show it."""
        if not assets:
            return
        menu = QMenu(self)
        if len(assets) == 1:
            asset = assets[0]
            menu.addAction("Copy KUID", lambda: self._copy(asset.kuid_text, "kuid"))
            menu.addAction("Copy Asset", lambda: self._copy(export.asset_line(asset), "asset"))
            menu.addAction(
                "Copy Asset details", lambda: self._copy(_rows_of(assets), "asset details")
            )
            menu.addSeparator()
            menu.addAction("Extract as individual CDP...", lambda: self._extract_to_file(asset))
        else:
            menu.addAction(
                "Copy KUID list", lambda: self._copy(export.kuid_list_text(assets), "kuid list")
            )
            menu.addAction(
                "Copy Asset list",
                lambda: self._copy(export.asset_list_text(assets, end=os.linesep), "asset list"),
            )
            menu.addAction(
                "Copy Asset details", lambda: self._copy(_rows_of(assets), "asset details")
            )
            menu.addSeparator()
            menu.addAction("Export KUID list...", lambda: self._export_kuids(assets))
            menu.addAction("Export Asset list...", lambda: self._export_names(assets))
            menu.addAction("Export Asset details...", lambda: self._export_rows(assets))
            menu.addAction("Extract as individual CDPs...", lambda: self._extract(assets))
        menu.exec(at)
        # the menu is only wanted while it is on screen
        menu.deleteLater()

    # ------------------------------------------------------------------
    # extracting
    # ------------------------------------------------------------------
    def extract_selected(self) -> None:
        """Write the selected assets - or the current one - out as CDP files."""
        chosen = self.table.selected_assets() or ([self.table.current_asset()] if self.table.current_asset() else [])
        if not chosen:
            self.status_message("No asset is selected.")
            return
        if len(chosen) == 1:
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
        """Ask for one .cdp file and write this one asset into it.

        The name the dialog starts with is the one the settings ask for, less
        the ".cdp" that :func:`cdpexplorer.chump.write_asset` puts back on.
        Whatever is already at that name does not stop the write: a file asked
        for by name is a file that is wanted, and a name that is taken gets a
        number added.
        """
        folder = Path(asset.source).parent if asset.source else Path(self._last_folder())
        suggested = str(folder / self._name_without_suffix(asset))
        name, _ = QFileDialog.getSaveFileName(
            self, "Extract as individual CDP", suggested, _FILE_FILTER
        )
        if not name:
            return
        try:
            packed = extract_assets(asset.source, [asset])
            written = write_asset(packed[0][1], name, SavePolicy.RENAME)
        except (ChumpError, OSError) as exc:
            self.status_message(f"Could not write {name}: {exc}")
            QMessageBox.warning(self, DISPLAY_NAME, f"Could not write the CDP file:\n{exc}")
            return
        self.status_message(f"Wrote {written}.")

    def _extract(self, assets: list[Asset]) -> None:
        """Ask for a folder, then write one CDP file per asset in it."""
        directory = QFileDialog.getExistingDirectory(
            self, "Extract to a folder", self._last_folder()
        )
        if not directory:
            return
        if self.worker is not None and self.worker.isRunning():
            self.status_message("An extraction is already running.")
            return

        style = NameStyle.from_settings(self.settings)
        policy = SavePolicy.parse(self.settings.save_policy)
        self.progress.setMaximum(len(assets))
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self.status_message(f"Extracting {len(assets)} assets to {directory}...")

        self.worker = ExtractWorker(assets, directory, style, policy)
        self.worker.progressed.connect(self._extract_progress)
        self.worker.failed.connect(self.status_message)
        self.worker.completed.connect(lambda report: self._extract_done(report, directory))
        self.worker.start()

    def _extract_progress(self, done: int, total: int) -> None:
        self.progress.setValue(done)
        self.status_message(f"Extracting {done} of {total}...")

    def _extract_done(self, report, directory: str) -> None:
        self.progress.setVisible(False)
        if report is None:
            self.status_message("The extraction stopped.")
            return
        self.status_message(f"{report.summary}. Files are in {directory}.")
        if report.problems:
            detail = "\n".join(message for _, message in report.problems[:10])
            more = "" if len(report.problems) <= 10 else f"\n... and {len(report.problems) - 10} more."
            QMessageBox.warning(self, DISPLAY_NAME, f"Some assets could not be written:\n{detail}{more}")

    def _name_without_suffix(self, asset: Asset) -> str:
        """What one asset would be called in a folder, without its .cdp."""
        style = NameStyle.from_settings(self.settings)
        folder = Path(asset.source).parent if asset.source else Path.home()
        return export_name(asset, folder, style).name

    # ------------------------------------------------------------------
    # settings and about
    # ------------------------------------------------------------------
    def open_settings(self) -> None:
        SettingsDialog(self.settings, self).exec()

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
    def _show_file(self, source: str) -> None:
        """Narrow the listing to one pack, or to every pack when it is empty.

        The tree asked: picking a file, an asset, a folder or one file inside
        an asset all say "this pack", and picking the root says "them all".
        Only the listing's own filter is touched, never the box above it, so
        a filter written there stays exactly as it was written.

        The file's entry in "File > Open" says whether it is the one being
        shown, and the save dialogs start in its folder.
        """
        self.table.set_file_filter(source)
        self.show_count()
        self._set_open_entry(source if source else None)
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
        """Where the last file was opened, or the folder of the rows on screen.

        Narrowing the listing to one file moves the save dialogs there: after
        picking that file, that is where its extraction belongs.  A listing of
        several files, or none, starts where the newest file that was opened
        sits - or in the home folder before there has been one.
        """
        entry = self._last_file()
        if entry is not None:
            return str(entry.parent) if entry.parent else "."
        for asset in reversed(self.table.assets):
            if asset.source and asset.source.parent:
                return str(asset.source.parent)
        return str(Path.home())

    def _last_file(self) -> Path | None:
        """The file the last file was opened from.

        None when nothing points at a single one: an empty listing, or a
        listing showing several packs at once.  A listing narrowed to one pack
        counts as pointing at it, whichever way it came to be narrowed.
        """
        if self.table.file_filter:
            return Path(self.table.file_filter)
        if len(self.opened) == 1:
            return self.opened[0]
        sources = self.table.sources()
        if len(sources) == 1:
            return Path(sources[0])
        return None


def _open_entry(path: Path) -> tuple[str, str]:
    """What one entry of the list remembers: a name to show, a file to open.

    The name is not a full path.  With a file picked out of a folder full of
    packs, the name is already what says which of them it was, and a whole
    path does not fit in a menu; it stays in the entry's tooltip and in the
    status message.
    """
    return path.name, str(path)


def _rows_of(assets: list[Asset]) -> str:
    """The assets as CSV rows in the grid's columns, with no line at the end."""
    return export.csv_rows_text(assets).rstrip("\r\n")


def _dropped_files(event) -> list[str]:
    """The dropped things that are CDP files, or nothing at all.

    A window that accepts a drop of, say, a folder would then have to say what
    it does with one, so anything that is not a CDP or a chump is left for
    whatever is behind the window to deal with.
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

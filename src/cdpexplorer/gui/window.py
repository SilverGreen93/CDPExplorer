"""The window: menus down the top, the listing in the middle, a status line below.

The window holds no parsing of its own - :mod:`cdpexplorer.chump` reads a CDP
file and :mod:`.table` shows what came back.  What lives here is the ordering
of the commands, the two dialogs, and the small decisions about when to bother
a person with a question: opening a file never asks for confirmation, extracting
always says where the files went.

Files are read as they are dropped or added, and the listing grows; "Close all"
empties it.  Nothing is written anywhere without being asked for.
"""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction, QKeySequence
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
)

from ..asset import Asset
from ..chump import ChumpError, SavePolicy, read_assets
from ..export import write_csv
from ..filenames import NameStyle
from ..settings import Settings
from .about import ABOUT_TITLE, about_html
from .extract import ExtractWorker
from .find_dialog import FindDialog
from .resources import APP_TITLE, DISPLAY_NAME, DROP_HINT, window_icon
from .settings_dialog import SettingsDialog
from .table import AssetTable

__all__ = ["CdpWindow"]

#: what the file dialogs offer: a CDP pack first, a loose chump second
_FILE_FILTER = (
    "Trainz CDP files (*.cdp);;Chump files (*.chump);;All files (*)"
)

#: extensions accepted when something is dropped on the window
_OPEN_SUFFIXES = (".cdp", ".chump")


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

        self.table = AssetTable()
        self.setCentralWidget(self.table)
        self.table.doubleClicked.connect(lambda _: self.extract_selected())

        self.find_dialog = FindDialog(self)
        self.find_dialog.find_next.connect(self._find_in_table)

        self.worker: ExtractWorker | None = None
        self._build_menus()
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
        self._add(file_menu, "&Add CDP...", QKeySequence.StandardKey.Open, self.add_files)
        self._add(file_menu, "Export as &CSV...", "Ctrl+E", self.export_csv)
        file_menu.addSeparator()
        self._add(file_menu, "&Close all", "Ctrl+W", self.close_all)
        self._add(file_menu, "E&xit", QKeySequence.StandardKey.Quit, self.close)

        edit_menu = self.menuBar().addMenu("&Edit")
        self._add(edit_menu, "Copy &KUID list", "Ctrl+K", self.copy_kuid_list)
        self._add(edit_menu, "Copy asset &list", "Ctrl+L", self.copy_asset_list)
        edit_menu.addSeparator()
        self._add(edit_menu, "&Find...", QKeySequence.StandardKey.Find, self.open_find)
        self._add(edit_menu, "Find &next", QKeySequence.StandardKey.FindNext, self.find_next)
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
        """Ask for CDP files and list their assets below the ones on screen."""
        names, _ = QFileDialog.getOpenFileNames(
            self, "Add CDP files", self._last_folder(), _FILE_FILTER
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
            self.status_message(str(exc))
            QMessageBox.warning(self, DISPLAY_NAME, str(exc))
            return False
        self.table.add_assets(assets)
        self.show_count()
        self.status_message(f"{len(assets)} assets from {Path(path).name}.")
        return True

    def close_all(self) -> None:
        """Empty the listing."""
        self.table.clear_assets()
        self.show_count()
        self.status_message("Closed.")

    # ------------------------------------------------------------------
    # taking things away
    # ------------------------------------------------------------------
    def export_csv(self) -> None:
        """Write the listing as a CSV file."""
        if not self.table.assets:
            self.status_message("There is nothing to export.")
            return
        suggested = Path(self._last_folder()) / "assets.csv"
        name, _ = QFileDialog.getSaveFileName(
            self, "Export as CSV", str(suggested), "CSV files (*.csv)"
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
    # extracting
    # ------------------------------------------------------------------
    def extract_selected(self) -> None:
        """Write the selected assets - or the current one - out as CDP files."""
        chosen = self.table.selected_assets() or ([self.table.current_asset()] if self.table.current_asset() else [])
        if not chosen:
            self.status_message("No asset is selected.")
            return
        self._extract(chosen)

    def extract_all(self) -> None:
        """Write every asset on screen out as its own CDP file."""
        if not self.table.assets:
            self.status_message("There is nothing to extract.")
            return
        self._extract(self.table.assets)

    def _extract(self, assets: list[Asset]) -> None:
        """Ask where to put them, then write them on a thread of its own."""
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

    # ------------------------------------------------------------------
    # finding
    # ------------------------------------------------------------------
    def open_find(self) -> None:
        """Open the search box, starting from the selected row's text."""
        asset = self.table.current_asset()
        self.find_dialog.start(asset.kuid_text if asset else "")

    def find_next(self) -> None:
        """Search again for whatever the search box holds."""
        text = self.find_dialog.edit.text()
        if not text:
            self.open_find()
            return
        self._find_in_table(text, self.find_dialog.match_case.isChecked())

    def _find_in_table(self, text: str, case_sensitive: bool) -> None:
        """Select the next row holding ``text``, after the one already selected."""
        if not text:
            self.table.set_filter("")
            self.show_count()
            return
        after = self.table.currentRow()
        row = self.table.find_row(text, case_sensitive=case_sensitive, after=after)
        if row < 0:
            self.status_message(f"No asset matches {text!r}.")
            return
        self.table.setRowHidden(row, False)
        self.table.selectRow(row)
        self.table.scrollToItem(self.table.item(row, 0))
        asset = self.table.asset_at(row)
        self.status_message(f"Found {asset.kuid_text if asset else text}.")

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
    def status_message(self, text: str) -> None:
        self.lbl_status.setText(text)
        self.statusBar().showMessage(text, 8000)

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

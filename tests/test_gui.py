"""Tests for the PyQt6 GUI.

They run offscreen - no window appears on anybody's screen - and the dialogs
that ask for a name, or say something, are answered from the test instead of by
a person, so nothing can block the run.  Everything here is skipped when PyQt6
is not installed: the reader, the listings and the command line are tested
without it.

The window keeps a settings file of its own in a scratch folder, because it
writes the size it was closed at as soon as it is closed: a test run has no
business filling in your real ``%APPDATA%\\CDPExplorer``.

The samples of ``test_files`` are only ever read; anything a window writes in a
test goes into ``tmp_path``.
"""

from __future__ import annotations

import csv
import io
import json
import os
import shutil
import struct
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import (  # noqa: E402
    QItemSelection,
    QItemSelectionModel,
    QMimeData,
    QPoint,
    Qt,
    QUrl,
)
from PyQt6.QtGui import QDropEvent  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QApplication,
    QDialogButtonBox,
    QFileDialog,
    QHeaderView,
    QMenu,
    QMessageBox,
    QToolButton,
    QTreeWidget,
)

from cdpexplorer import __version__  # noqa: E402
from cdpexplorer import authors as name_cache  # noqa: E402
from cdpexplorer import extraction as extraction_module  # noqa: E402
from cdpexplorer import recent as recent_store  # noqa: E402
from cdpexplorer import settings as kept  # noqa: E402
from cdpexplorer.asset import (  # noqa: E402
    COLUMNS,
    COL_AUTHOR,
    COL_BUILD,
    COL_DESCRIPTION,
    COL_ERA,
    COL_KIND,
    COL_KUID,
    COL_USERNAME,
    GRID_COLUMNS,
    Asset,
)
from cdpexplorer import unpack as unpacking_module  # noqa: E402
from cdpexplorer.chump import asset_contents, extract_assets, read_assets  # noqa: E402
from cdpexplorer.gui import CdpWindow, resources  # noqa: E402
from cdpexplorer.gui import authors as lookup_runs  # noqa: E402
from cdpexplorer.gui import open as reader_module  # noqa: E402
from cdpexplorer.gui.tree import FileTree  # noqa: E402
from cdpexplorer.gui.window import _OPEN_SUFFIXES  # noqa: E402
from cdpexplorer.gui.settings_dialog import SettingsDialog  # noqa: E402
from cdpexplorer.gui.statistics import (  # noqa: E402
    StatisticsDialog,
    asset_matches,
    counts_csv_text,
    statistics_counts,
)
from cdpexplorer.kuid import Kuid  # noqa: E402

SAMPLES = Path(__file__).parent / "test_files"

#: the sample archive's branch in the tree: its name, then what its own header
#: said it was - a version 0 archive, which has no Trainz build field
CMPA_BRANCH = "5kuids.cmpa (v0)"


def expected_text(name: str) -> str:
    """One of the listing files beside the samples, as it stands on disk."""
    return (SAMPLES / name).read_text(encoding="utf-8-sig")


@pytest.fixture(scope="session")
def qapp():
    """One application for the whole run: Qt lets there be only one."""
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def settings_folder(monkeypatch, tmp_path_factory):
    """The folder the program keeps its own files in, moved to a scratch folder.

    Three things come with it.  The box a first run asks about the author names is
    switched off: a box that waits for a button waits forever in a test run, and
    the tests about that box put the window's own question back.  And the author
    lookup is closed, so that no test that opens a pack asks Auran anything - the
    tests about names answer the page from a dict instead.  The list of packs
    opened lately goes in that same scratch folder, so a test run does not leave
    its sample packs in somebody's real ``recent.json``.
    """
    folder = tmp_path_factory.mktemp("settings")
    monkeypatch.setattr(kept, "config_dir", lambda: folder)
    monkeypatch.setattr(recent_store, "config_dir", lambda: folder)
    monkeypatch.setattr(CdpWindow, "_ask_about_author_names", lambda win: None)
    monkeypatch.setitem(kept._DEFAULTS, "resolve_authors", False)
    return folder


@pytest.fixture
def window(qapp):
    win = CdpWindow()
    yield win
    win.close()


@pytest.fixture
def five_st(window):
    """A window with the five-asset sample already opened in it."""
    window.open_paths([str(SAMPLES / "5kuids.cdp")])
    wait_for_open(window)
    return window


@pytest.fixture
def picks(monkeypatch):
    """The dialogs that ask for a name, answered from a list.

    ``choose`` is the list of answers, in the order the dialogs are asked; a
    blank stands for a dialog closed without choosing anything.
    """
    picker = _Picks()
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", staticmethod(picker.ask_many))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(picker.ask_name))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", picker.ask_folder)
    return picker


class _Picks:
    """What the file dialogs were asked, and what they were answered with."""

    def __init__(self) -> None:
        self.choose: list[str] = []
        #: what each save dialog was answered with for the kind of file, in the
        #: same order as the names: nothing stands for a dialog left on the kind
        #: it opened on, which is what a person who never touched that box does
        self.kinds: list[str] = []
        #: one entry per question: which dialog, what it was titled, what it
        #: was offering to start from, and what kinds it was offering to show
        self.asked: list[tuple[str, str, str, str]] = []

    def _answer(self) -> str:
        return self.choose.pop(0) if self.choose else ""

    def _kind(self) -> str:
        return self.kinds.pop(0) if self.kinds else ""

    def ask_many(self, parent, title, start, filters="", *args, **kwargs):
        """The list of files asked for, as the dialog would return them."""
        self.asked.append(("many", title, str(start), filters))
        chosen = self._answer()
        return ([chosen] if chosen else []), ""

    def ask_name(self, parent, title, start, filters="", *args, **kwargs):
        self.asked.append(("save", title, str(start), filters))
        return self._answer(), self._kind()

    def ask_folder(self, parent, title, start="", *args, **kwargs):
        # the folder dialog shows no kinds at all, so it gets an empty one
        self.asked.append(("folder", title, str(start), ""))
        return self._answer()


@pytest.fixture(autouse=True)
def said(monkeypatch):
    """Every message box, written down instead of shown.

    Shown for every test: a box left on screen would sit there waiting for a
    click that nobody is going to give it.
    """
    shown: list[tuple[str, str, str]] = []

    def record(kind):
        def respond(parent, title, text, *args, **kwargs):
            shown.append((kind, title, text))
            return QMessageBox.StandardButton.Ok

        return respond

    for name in ("warning", "information", "critical", "question"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(record(name)))
    return shown


def dropped(window, *paths: str) -> QDropEvent:
    """A drop of these files, onto the middle of the window.

    The event only borrows the mime data, so it is kept next to the event: an
    event whose data had gone away takes the interpreter down with it.
    """
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
    event = QDropEvent(
        window.rect().center().toPointF(),
        Qt.DropAction.CopyAction,
        data,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    event.mime = data
    return event


def wait_for_open(win) -> None:
    """Let the reading run finish, and its answers reach the window.

    Files are read on a thread of their own, so a test that wants the listing to
    be filled has to wait for the run and then let the signals in, exactly as
    :func:`wait_for_extraction` does for a run that writes.
    """
    assert win.worker is not None, "no reading run was started"
    win.worker.wait(10000)
    app = QApplication.instance()
    assert app is not None
    app.processEvents()


# ---------------------------------------------------------------------------
# the window, before anything is opened
# ---------------------------------------------------------------------------
def test_the_window_opens_with_an_empty_listing(window):
    assert window.table.rowCount() == 0
    assert window.lbl_count.text() == "0 assets."
    assert "Add a CDP file" in window.lbl_status.text()


def test_the_window_calls_itself_by_the_name_a_person_reads(window):
    assert window.windowTitle() == resources.APP_TITLE
    assert resources.APP_TITLE.startswith("CDP Explorer ")
    assert resources.DISPLAY_NAME == "CDP Explorer"


def test_the_menus_hold_the_commands_a_person_asks_of_the_files(window):
    """What each menu offers, in the order it offers it, separators included.

    The File and Edit menus are about the opened packs as a whole; the Assets
    menu is about what the listing points at, and moves with it.
    """
    menus = [action.text().replace("&", "") for action in window.menuBar().actions()]
    assert menus == ["File", "Edit", "Asset", "Tools", "Help"]

    assert menu_entries(window, "File") == [
        "Open file...",
        "Recent files",
        "Close all",
        "---",
        "Export KUID list...",
        "Export Asset list...",
        "Export Asset details...",
        "---",
        "Extract as individual CDPs...",
        "Pack to CDP...",
        "Unpack all files to...",
        "---",
        "Exit",
    ]
    assert menu_entries(window, "Edit") == [
        "Copy KUID list",
        "Copy Asset list",
        "Copy Asset details",
        "---",
        "Settings...",
    ]

    assert menu_shortcuts(window, "File") == {
        "Open file...": "Ctrl+O",
        "Recent files": "",
        "Close all": "Ctrl+W",
        "Export KUID list...": "",
        "Export Asset list...": "",
        "Export Asset details...": "Ctrl+E",
        "Extract as individual CDPs...": "Ctrl+X",
        "Pack to CDP...": "Ctrl+P",
        "Unpack all files to...": "Ctrl+U",
        "Exit": "Alt+F4",
    }
    assert menu_shortcuts(window, "Edit") == {
        "Copy KUID list": "Ctrl+K",
        "Copy Asset list": "Ctrl+L",
        "Copy Asset details": "",
        "Settings...": "Ctrl+,",
    }

    assert menu_entries(window, "Tools") == [
        "Statistics...",
        "Find duplicate assets",
        "Find assets with multiple versions",
        "Find conflicting assets",
    ]
    assert menu_shortcuts(window, "Tools") == {
        "Statistics...": "",
        "Find duplicate assets": "",
        "Find assets with multiple versions": "",
        "Find conflicting assets": "",
    }


# ---------------------------------------------------------------------------
# opening a file
# ---------------------------------------------------------------------------
def test_opening_a_pack_lists_every_asset_it_holds(five_st):
    assert five_st.table.rowCount() == 5
    assert five_st.lbl_count.text() == "5 assets."
    assert "5 assets from 5kuids.cdp" in five_st.lbl_status.text()


def test_the_columns_hold_what_the_pack_says(five_st):
    assert five_st.table.item(0, COL_KUID).text() == "<kuid:303030:10091>"
    assert five_st.table.item(0, COL_USERNAME).text() == "Al_trava_1"
    assert five_st.table.item(0, COL_AUTHOR).text() == "#303030"
    assert five_st.table.item(0, COL_KIND).text() == "scenery"
    assert five_st.table.item(0, COL_ERA).text() == "1950s"


def test_the_grid_has_no_filename_column(five_st):
    """Which pack a row came from is the tree's business, not a column's.

    The CSV still writes the column: a listing saved to disk has no tree
    beside it, and the old program wrote it too.
    """
    labels = [
        five_st.table.horizontalHeaderItem(column).text()
        for column in range(five_st.table.columnCount())
    ]
    assert labels == list(GRID_COLUMNS)
    assert "Filename" not in labels
    assert five_st.table.columnCount() == len(COLUMNS) - 1


def test_opening_a_second_pack_adds_to_the_listing(five_st):
    five_st.open_paths([str(SAMPLES / "wozek lxd2.cdp")])
    wait_for_open(five_st)
    assert five_st.table.rowCount() == 6
    assert five_st.lbl_count.text() == "6 assets."


def test_a_pack_opened_afterwards_leaves_the_rows_already_on_screen(five_st):
    """The listing is added to, not filled in again from the start.

    The rows that were there are the same rows, and every row still knows which
    asset it stands for: what a sort, a filter or an extraction picks up after a
    new pack arrives is the same asset it picked up before it did.
    """
    held = [five_st.table.item(row, 0) for row in range(5)]

    five_st.open_paths([str(SAMPLES / "wozek lxd2.cdp")])
    wait_for_open(five_st)

    for row, item in enumerate(held):
        assert five_st.table.item(row, 0) is item, f"row {row} was rebuilt"
    assert five_st.table.asset_at(0).source.name == "5kuids.cdp"
    assert five_st.table.asset_at(5).source.name == "wozek lxd2.cdp"


def test_a_pack_that_cannot_be_read_says_why_and_lists_nothing(window, said, tmp_path):
    broken = tmp_path / "not-a-pack.cdp"
    broken.write_bytes(b"not a chump at all")

    window.open_paths([str(broken)])
    wait_for_open(window)

    assert window.table.rowCount() == 0
    assert said[0][0] == "warning"
    assert "not a CDP file" in said[0][2]
    assert "not-a-pack.cdp" in window.lbl_status.text()


def test_a_pack_named_on_the_command_line_is_opened_at_once(qapp):
    win = CdpWindow([str(SAMPLES / "5kuids.cdp")])
    wait_for_open(win)
    assert win.table.rowCount() == 5
    win.close()


def test_a_pack_that_is_not_there_is_reported_and_the_window_still_opens(qapp, said):
    win = CdpWindow(["no such pack.cdp"])
    wait_for_open(win)
    assert win.table.rowCount() == 0
    assert said, "the reason still has to be said"
    win.close()


def test_a_pack_that_cannot_be_understood_names_itself_in_the_complaint(five_st, said, tmp_path):
    """Which pack failed has to be in the message, not just what went wrong.

    Several packs can be open at once, so a status line about "the tag at byte
    4711" would leave a person guessing which file to go and look at.
    """
    broken = tmp_path / "half a pack.cdp"
    broken.write_bytes((SAMPLES / "5kuids.cdp").read_bytes()[:1000])

    five_st.open_paths([str(broken)])
    wait_for_open(five_st)

    assert "half a pack.cdp" in five_st.lbl_status.text()
    assert "half a pack.cdp" in said[-1][2]
    assert five_st.table.rowCount() == 5, "the pack already open is left as it was"


def test_the_open_dialog_adds_what_it_was_answered_with(window, picks):
    picks.choose = [str(SAMPLES / "5kuids.cdp")]
    window.add_files()
    wait_for_open(window)

    assert window.table.rowCount() == 5
    assert picks.asked[0][0] == "many"


def test_the_open_dialog_offers_every_kind_at_once_first(window, picks):
    """One entry for anything the window reads, then each kind on its own."""
    picks.choose = [str(SAMPLES / "5kuids.cdp")]
    window.add_files()
    wait_for_open(window)

    entries = picks.asked[0][3].split(";;")
    label, _, patterns = entries[0].partition(" (")
    assert (label, patterns.rstrip(")")) == ("All supported files", "*.cdp *.cdp2 *.chump *.cmpa")
    assert entries[1] == "Trainz CDP files (*.cdp)"
    assert entries[2] == "Trainz CDP2 files (*.cdp2)"
    assert entries[3] == "Chump files (*.chump)"
    assert entries[4] == "CMPA archives (*.cmpa)"
    assert entries[-1] == "All files (*)"


def test_the_open_dialog_offers_exactly_what_a_drop_accepts(window, picks):
    """The dialog and the drop cannot drift apart: one list says both."""
    picks.choose = [""]
    window.add_files()

    first = picks.asked[0][3].split(";;")[0]
    for suffix in _OPEN_SUFFIXES:
        assert f"*{suffix}" in first, suffix
    assert len(_OPEN_SUFFIXES) == len(first.split(" (")[1].rstrip(")").split())


def test_nothing_chosen_in_the_add_dialog_changes_nothing(window, picks):
    picks.choose = [""]
    window.add_files()
    assert window.table.rowCount() == 0


def test_a_file_can_be_dropped_on_the_window(window):
    window.dropEvent(dropped(window, SAMPLES / "5kuids.cdp"))
    wait_for_open(window)
    assert window.table.rowCount() == 5


def test_two_files_can_be_dropped_at_once(window):
    window.dropEvent(dropped(window, SAMPLES / "5kuids.cdp", SAMPLES / "wozek lxd2.cdp"))
    wait_for_open(window)
    assert window.table.rowCount() == 6


def test_dropping_something_that_is_not_a_pack_does_nothing(window, five_st):
    window.dropEvent(dropped(window, SAMPLES / "5kuids.csv"))
    assert five_st.table.rowCount() == 5


def test_a_pack_named_cdp2_can_be_dropped_on_the_window(window):
    """A .cdp2 is a pack like any other, wherever it arrived from."""
    window.dropEvent(dropped(window, SAMPLES / "sig_shunt.cdp2"))
    wait_for_open(window)

    assert window.table.rowCount() == 4
    assert window.lbl_status.text() == "4 assets from sig_shunt.cdp2."


def test_a_pack_named_cdp2_opens_like_a_pack_named_cdp(window, tmp_path):
    """A pack carrying the .cdp2 ending is a pack, and reads as one.

    This is the shape a real .cdp2 turned out to be: an ordinary CDP file under
    that name, so what matters is that the window takes the name at all - which
    is said here by putting one pack under the other ending rather than by
    trusting the sample that came that way.
    """
    pack = tmp_path / "Content Dispatcher Pack.cdp2"
    shutil.copyfile(SAMPLES / "5kuids.cdp", pack)

    window.open_paths([str(pack)])
    wait_for_open(window)

    assert window.table.rowCount() == 5
    assert window.lbl_count.text() == "5 assets."
    assert window.lbl_status.text() == "5 assets from Content Dispatcher Pack.cdp2."


def test_close_all_empties_the_listing(five_st):
    five_st.close_all()
    assert five_st.table.rowCount() == 0
    assert five_st.lbl_count.text() == "0 assets."


# ---------------------------------------------------------------------------
# the packs opened lately
# ---------------------------------------------------------------------------
def recent_actions(window):
    """The Recent files submenu's items, separators dropped: the packs, then the clearing."""
    submenu = next(
        action.menu()
        for action in window_menu(window, "File").actions()
        if action.menu() is not None
    )
    return [action for action in submenu.actions() if not action.isSeparator()]


def recent_labels(window) -> list[str]:
    """What the Recent files menu says, in the order it says it."""
    return labels(recent_actions(window))


def test_a_pack_opened_lands_in_the_recent_files_menu(five_st):
    assert recent_labels(five_st) == ["5kuids.cdp", "Clear list"]


def test_the_packs_opened_lately_are_listed_newest_first(window):
    window.open_paths([str(SAMPLES / "5kuids.cdp")])
    wait_for_open(window)
    window.open_paths([str(SAMPLES / "wozek lxd2.cdp")])
    wait_for_open(window)

    assert recent_labels(window) == ["wozek lxd2.cdp", "5kuids.cdp", "Clear list"]


def test_a_pack_opened_twice_is_offered_once(window):
    """The menu is a record of which packs, not of how often they were opened."""
    window.open_paths([str(SAMPLES / "5kuids.cdp")])
    wait_for_open(window)
    window.open_paths([str(SAMPLES / "5kuids.cdp")])
    wait_for_open(window)

    assert window.table.rowCount() == 10, "the listing does list it twice, as opening it always did"
    assert recent_labels(window) == ["5kuids.cdp", "Clear list"]


def test_choosing_a_recent_pack_opens_it(window):
    """The menu saves the finding, and the opening is the ordinary one."""
    window.open_paths([str(SAMPLES / "5kuids.cdp")])
    wait_for_open(window)
    window.close_all()
    assert window.table.rowCount() == 0

    recent_actions(window)[0].trigger()
    wait_for_open(window)

    assert window.table.rowCount() == 5
    assert window.lbl_status.text() == "5 assets from 5kuids.cdp."


def test_the_recent_menu_is_rewritten_as_it_opens(window):
    """A pack opened by any route is there the next time the menu is opened."""
    window.recent.remember(SAMPLES / "sig_shunt.cdp2")
    assert recent_labels(window) == ["Clear list"], "not written into the menu until it opens"

    window.recent_menu.aboutToShow.emit()
    assert recent_labels(window) == ["sig_shunt.cdp2", "Clear list"]


def test_a_pack_that_has_gone_is_listed_but_cannot_be_chosen(window, tmp_path):
    """It may be on a drive that is away, so the name stays and the promise goes."""
    gone = tmp_path / "yesterday.cdp"
    window.recent.remember(gone)
    window.fill_recent_menu()

    action = recent_actions(window)[0]
    assert action.text() == "yesterday.cdp"
    assert not action.isEnabled()
    assert str(gone.resolve()) == action.toolTip()


def test_two_packs_of_the_one_name_are_offered_by_their_whole_names(window, tmp_path):
    """``copy.cdp`` twice over is two entries nobody can tell apart."""
    first = tmp_path / "here" / "copy.cdp"
    other = tmp_path / "there" / "copy.cdp"
    for one in (first, other):
        one.parent.mkdir(parents=True)
        one.write_bytes(b"ACS$")
    window.recent.remember_all([first, other])
    window.fill_recent_menu()

    assert recent_labels(window)[:2] == [str(first.resolve()), str(other.resolve())]


def test_a_pack_that_could_not_be_read_is_not_offered_again(window, tmp_path):
    """A file that never opened is not something to offer somebody back."""
    broken = tmp_path / "not-a-pack.cdp"
    broken.write_text("this is not a pack", encoding="utf-8")
    window.open_paths([str(broken)])
    wait_for_open(window)

    assert window.recent.paths() == []
    assert recent_labels(window) == ["Clear list"]


def test_only_ten_names_are_offered(window, tmp_path):
    for number in range(recent_store.LIMIT + 3):
        pack = tmp_path / f"pack{number}.cdp"
        pack.write_bytes(b"ACS$")
        window.recent.remember(pack)
    window.fill_recent_menu()

    assert len(recent_actions(window)) == recent_store.LIMIT + 1, "ten names and the clearing"


def test_clearing_the_list_forgets_the_packs_opened(five_st):
    five_st.clear_recent()

    assert labels(recent_actions(five_st)) == ["Clear list"]
    assert not recent_actions(five_st)[0].isEnabled(), "nothing to clear, so nothing to click"
    assert five_st.lbl_status.text().startswith("Cleared the list of recent files")
    assert json.loads(recent_store.recent_file().read_text(encoding="utf-8")) == []


def test_the_recent_list_outlives_the_window(window, qapp):
    """The next window offers the packs this one opened, from the settings folder."""
    window.open_paths([str(SAMPLES / "5kuids.cdp")])
    wait_for_open(window)

    second = CdpWindow()
    try:
        assert recent_labels(second) == ["5kuids.cdp", "Clear list"]
    finally:
        second.close()


def test_a_recent_list_that_cannot_be_read_is_said_and_the_window_carries_on(
    settings_folder, qapp
):
    """The list is a convenience: a list that is no good costs a line, not a pack."""
    (settings_folder / "recent.json").write_text("{ not json", encoding="utf-8")
    win = CdpWindow()
    try:
        assert "could not read" in win.lbl_status.text()
        win.open_paths([str(SAMPLES / "5kuids.cdp")])
        wait_for_open(win)
        assert win.table.rowCount() == 5
        assert "5kuids.cdp" in recent_labels(win)
    finally:
        win.close()


# ---------------------------------------------------------------------------
# a pack named .cdp2, opened in the window
# ---------------------------------------------------------------------------
@pytest.fixture
def named_cdp2(window):
    """A window with the ``sig_shunt.cdp2`` sample opened in it.

    That pack is a real ``.cdp2`` - four signals in a pack the game downloaded
    under that ending - so the window is reading a name it did not choose and a
    pack it did not write.
    """
    window.open_paths([str(SAMPLES / "sig_shunt.cdp2")])
    wait_for_open(window)
    return window


def test_a_pack_named_cdp2_lists_what_it_holds(named_cdp2):
    assert named_cdp2.table.rowCount() == 4
    assert named_cdp2.lbl_count.text() == "4 assets."
    assert named_cdp2.table.item(0, 0).text() == "<kuid:330374:1142>"
    assert named_cdp2.table.item(3, 1).text() == "Sig AS mechanical shunting disc single elevated TC RH"


def test_a_pack_named_cdp2_fills_the_columns_the_way_a_pack_does(named_cdp2):
    """The tags behind the columns are the same tags, whatever the ending is."""
    row = [named_cdp2.table.item(1, column).text() for column in range(len(GRID_COLUMNS) - 1)]
    assert row == [
        "<kuid:330374:1143>",
        "Sig AS mechanical shunting disc single elevated RH",
        "#330374",
        "mosignal",
        "WA",
        "2.8",
        "uk",
        "",
    ]
    assert named_cdp2.table.item(1, COL_DESCRIPTION).text().startswith("A mechanical shunting disc signal")


def test_the_tree_holds_a_pack_named_cdp2_as_one_branch(named_cdp2):
    pack = branch(named_cdp2, "sig_shunt.cdp2")

    assert pack is not None
    assert [text_of(pack.child(row)) for row in range(pack.childCount())] == [
        "<kuid:330374:1142>",
        "<kuid:330374:1143>",
        "<kuid:330374:1144>",
        "<kuid:330374:1145>",
    ]


def test_a_pack_named_cdp2_can_be_filtered_and_narrowed(named_cdp2):
    named_cdp2.filter_bar.filter_field.setText("RH")
    assert named_cdp2.lbl_count.text() == "2 of 4 assets."

    named_cdp2.file_tree.setCurrentItem(branch(named_cdp2, "sig_shunt.cdp2"))
    assert named_cdp2.lbl_count.text() == "2 of 4 assets."


def test_an_asset_of_a_pack_named_cdp2_comes_out_as_a_cdp_file(named_cdp2, picks, tmp_path):
    """What comes out is a CDP file, whatever the pack was called."""
    named_cdp2.table.clearSelection()
    named_cdp2.table.selectRow(2)
    picks.choose = [str(tmp_path / "signal.cdp")]

    named_cdp2._extract_these()

    written = tmp_path / "signal.cdp"
    assert [asset.kuid_text for asset in read_assets(written)] == ["<kuid:330374:1144>"]


def test_an_asset_asked_for_with_a_cdp2_name_is_written_as_one(named_cdp2, picks, tmp_path):
    """The ending the dialog answers with is the ending that gets written.

    A ``.cdp2`` is the same container under the other name, which is how these
    packs arrive from the game, so "one.cdp2" is not a name the program argues
    with - and what it wrote reads back as the asset that went in.
    """
    named_cdp2.table.clearSelection()
    named_cdp2.table.selectRow(0)
    picks.choose = [str(tmp_path / "one.cdp2")]

    named_cdp2._extract_these()

    assert [path.name for path in tmp_path.iterdir()] == ["one.cdp2"]
    written = tmp_path / "one.cdp2"
    assert [asset.kuid_text for asset in read_assets(written)] == ["<kuid:330374:1142>"]


def test_the_lists_copied_from_a_cdp2_match_the_files_beside_it(named_cdp2, qapp):
    """The two whole-listing copies, against what the old program wrote here.

    Clipboard lines are compared as lines: the asset list on the clipboard ends
    the way this system writes, the file was written by something else.
    """
    named_cdp2.copy_kuid_list()
    assert qapp.clipboard().text() == expected_text("sig_shunt_kuids.txt")

    named_cdp2.copy_asset_list()
    assert qapp.clipboard().text().splitlines() == expected_text("sig_shunt_assets.txt").splitlines()


# ---------------------------------------------------------------------------
# a CMPA archive, opened in the window
# ---------------------------------------------------------------------------
@pytest.fixture
def named_cmpa(window):
    """A window with the ``5kuids.cmpa`` sample opened in it.

    That archive holds the same five assets as ``5kuids.cdp``, packed by Content
    Manager Plus as one chump document per asset rather than one document for
    all five: a file this program did not write, in a shape the game never uses.
    """
    window.open_paths([str(SAMPLES / "5kuids.cmpa")])
    wait_for_open(window)
    return window


def test_an_archive_lists_what_it_holds(named_cmpa):
    assert named_cmpa.table.rowCount() == 5
    assert named_cmpa.lbl_count.text() == "5 assets."
    assert named_cmpa.lbl_status.text() == "5 assets from 5kuids.cmpa."


def test_an_archive_lists_its_assets_in_its_own_order(named_cmpa):
    """The listing follows the archive's records, not a contents-table.

    The same five assets run in a different order in ``5kuids.cdp``: CMP put the
    two scenery assets together, where the pack has a piece of track between.
    """
    assert [named_cmpa.table.item(row, 0).text() for row in range(5)] == [
        "<kuid:303030:10091>",
        "<kuid:303030:10092>",
        "<kuid:5699:3200131>",
        "<kuid:5699:320014>",
        "<kuid:5699:223000>",
    ]


def test_an_archive_fills_the_columns_the_way_a_pack_does(named_cmpa):
    """The tags behind the columns are the same tags, however they were packaged."""
    row = [named_cmpa.table.item(4, column).text() for column in range(len(GRID_COLUMNS))]

    assert row == [
        "<kuid:5699:223000>",
        "1w ancor",
        "#5699",
        "track",
        "WX",
        "1.3",
        "RO",
        "2000s",
        "",
    ]


def test_an_archive_can_be_dropped_on_the_window(window):
    """A dropped archive is opened like a pack: the name is not the question."""
    window.dropEvent(dropped(window, SAMPLES / "5kuids.cmpa"))
    wait_for_open(window)

    assert window.table.rowCount() == 5
    assert window.lbl_status.text() == "5 assets from 5kuids.cmpa."


def test_the_tree_holds_an_archive_as_one_branch(named_cmpa):
    pack = branch(named_cmpa, CMPA_BRANCH)

    assert [text_of(pack.child(row)) for row in range(pack.childCount())] == [
        "<kuid:303030:10091>",
        "<kuid:303030:10092>",
        "<kuid:5699:3200131>",
        "<kuid:5699:320014>",
        "<kuid:5699:223000>",
    ]


def test_the_files_an_archive_asset_holds_hang_under_its_kuid(named_cmpa):
    """The tree's file listing, straight out of the archive's own folders.

    CMP wrote the files inside ``b`` and ``e`` in sorted order where the pack of
    the same assets has them as the author left them, and the tree shows what
    the archive says, folders and all.
    """
    asset_branch = branch(named_cmpa, CMPA_BRANCH).child(3)
    assert text_of(asset_branch) == "<kuid:5699:320014>"

    assert [text_of(asset_branch.child(row)) for row in range(asset_branch.childCount())] == [
        "b",
        "block2-block3_a.texture.txt",
        "block2-block4_a.texture.txt",
        "block2.bmp",
        "block3_a.bmp",
        "block4_a.bmp",
        "cb.im",
        "e",
    ]
    folder = asset_branch.child(0)
    assert [text_of(folder.child(row)) for row in range(folder.childCount())] == [
        "b.im",
        "block2-block3_a.texture.txt",
        "block2-block4_a.texture.txt",
        "block2.bmp",
        "block3_a.bmp",
        "block4_a.bmp",
    ]


def test_an_archive_and_the_pack_of_the_same_assets_are_two_branches(five_st):
    """The same five kuids open twice over, and the tree keeps them apart.

    The archive is a copy of the pack's assets made by another program, so
    opening both puts every kuid in this sample on the listing twice.
    """
    five_st.open_paths([str(SAMPLES / "5kuids.cmpa")])
    wait_for_open(five_st)

    assert five_st.lbl_count.text() == "10 assets."
    root = five_st.file_tree.topLevelItem(0)
    assert [text_of(root.child(row)) for row in range(root.childCount())] == [
        "5kuids.cdp",
        CMPA_BRANCH,
    ]

    picked(five_st, branch(five_st, CMPA_BRANCH))
    assert five_st.lbl_count.text() == "5 of 10 assets."


def test_the_archive_s_own_branch_is_the_one_a_row_reveals(five_st, qapp):
    """A row says which file it came from, and the tree opens that one.

    Both branches hold ``<kuid:303030:10091>``, so the kuid alone would not
    settle which is meant.
    """
    on_screen(five_st, qapp)
    five_st.open_paths([str(SAMPLES / "5kuids.cmpa")])
    wait_for_open(five_st)

    five_st.table.doubleClicked.emit(five_st.table.model().index(5, 0))

    revealed = five_st.file_tree.currentItem()
    assert text_of(revealed) == "<kuid:303030:10091>"
    assert text_of(revealed.parent()) == CMPA_BRANCH


def test_an_asset_of_an_archive_comes_out_as_a_cdp_file(named_cmpa, picks, tmp_path):
    """An archive is a way of carrying assets, not a shape to hand one over in."""
    named_cmpa.table.clearSelection()
    named_cmpa.table.selectRow(2)
    picks.choose = [str(tmp_path / "bridge.cdp")]

    named_cmpa._extract_these()

    written = tmp_path / "bridge.cdp"
    assert [asset.kuid_text for asset in read_assets(written)] == ["<kuid:5699:3200131>"]


def test_every_asset_of_an_archive_is_extracted_to_a_folder(named_cmpa, picks, qapp, tmp_path):
    picks.choose = [str(tmp_path)]
    named_cmpa.extract_all()
    wait_for_extraction(named_cmpa, qapp)

    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "kuid 303030 10091.cdp",
        "kuid 303030 10092.cdp",
        "kuid 5699 223000.cdp",
        "kuid 5699 3200131.cdp",
        "kuid 5699 320014.cdp",
    ]
    assert "5 saved" in named_cmpa.lbl_status.text()


def test_the_lists_copied_from_an_archive_match_the_ones_beside_the_pack(named_cmpa, qapp):
    """The same five assets, the same names: only the order is the archive's.

    The old program wrote those files for the pack, so the lines are compared as
    sets - a listing is the same listing whoever wrote the file it came from.
    """
    named_cmpa.copy_kuid_list()
    assert sorted(qapp.clipboard().text().split(",")) == sorted(
        expected_text("5kuids_kuids.txt").split(",")
    )

    named_cmpa.copy_asset_list()
    assert sorted(qapp.clipboard().text().splitlines()) == sorted(
        expected_text("5kuids_assets.txt").splitlines()
    )


# ---------------------------------------------------------------------------
# sorting and filtering
# ---------------------------------------------------------------------------
def test_sorting_a_column_moves_the_whole_row(five_st):
    five_st.table.sortItems(1)
    assert five_st.table.item(0, 1).text() == "0wires 0 pylons cat bridge1"
    assert five_st.table.item(0, 0).text() == "<kuid:5699:3200131>"


def test_every_column_can_be_resized_by_hand(five_st):
    """Nothing is welded to its text: any header edge drags any column."""
    header = five_st.table.horizontalHeader()
    for name in ("KUID", "Username", "Author", "Kind", "Class", "Build", "Region", "Era", "Description"):
        mode = header.sectionResizeMode(COLUMNS.index(name))
        assert mode == QHeaderView.ResizeMode.Interactive, name


def test_a_long_region_does_not_widen_the_column(five_st):
    """Region is sized by the person looking, not by the longest answer.

    Like Era, it keeps the width a header starts with: one asset filed under a
    long region should not push the columns after it out of the window.
    """
    column = COLUMNS.index("Region")
    width = five_st.table.columnWidth(column)
    assert width == five_st.table.horizontalHeader().defaultSectionSize()
    assets = read_assets(SAMPLES / "5kuids.cdp")
    assets[0].category_region = "a region name much longer than the others"
    five_st.table.set_assets(assets)
    assert five_st.table.columnWidth(column) == width


def test_a_column_a_person_moved_keeps_that_width(five_st):
    """The widths are worked out as the listing arrives, not every time after.

    A sort, a filter or a pick in the tree may hide rows and move them, but the
    column keeps the width it was dragged to until a listing really changes.
    """
    column = COLUMNS.index("KUID")
    five_st.table.setColumnWidth(column, 40)
    five_st.table.sortItems(COLUMNS.index("Class"))
    five_st.table.set_filter("cat")
    assert five_st.table.columnWidth(column) == 40


def test_a_new_listing_sizes_the_columns_again(five_st):
    """A hand-made width is good until the next listing is filled in."""
    column = COLUMNS.index("KUID")
    five_st.table.setColumnWidth(column, 40)
    five_st.table.set_assets(list(five_st.table.assets))
    widest = max(
        five_st.table.fontMetrics().horizontalAdvance(five_st.table.item(row, column).text())
        for row in range(five_st.table.rowCount())
    )
    assert five_st.table.columnWidth(column) >= widest + 16


def test_the_fit_looks_at_the_rows_the_filter_hides(five_st):
    """A listing narrowed to nothing still sizes itself to everything.

    Only the rows on screen are measured, so the rows a filter has tucked away
    are shown for the measuring: otherwise the next pack would cut off what the
    first one had to say.
    """
    table = five_st.table
    column = COLUMNS.index("Kind")
    longest = "a kind no other row mentions"
    table.item(0, column).setText(longest)
    table.set_filter("nothing like this anywhere")
    assert all(table.isRowHidden(row) for row in range(table.rowCount()))
    table.add_assets(read_assets(SAMPLES / "5kuids.cdp")[:1])
    assert table.columnWidth(column) >= table.fontMetrics().horizontalAdvance(longest) + 16


def test_the_author_column_fits_the_ids_it_holds(five_st):
    """Two authors in the sample, and the column is as wide as the wider one."""
    column = COLUMNS.index("Author")
    widest = max(
        five_st.table.fontMetrics().horizontalAdvance(five_st.table.item(row, column).text())
        for row in range(five_st.table.rowCount())
    )
    assert five_st.table.columnWidth(column) >= widest + 16


def test_an_auto_fit_column_grows_for_the_text_it_holds(five_st):
    """Qt starts every column at ~100px; the kuids in the sample are longer."""
    assert five_st.table.columnWidth(COLUMNS.index("KUID")) > 100


def test_an_auto_fit_column_leaves_room_beyond_the_widest_text(five_st):
    """The delegate draws wider than Qt's plain hint, so the fit adds slack.

    Without it the longest text lands a pixel past the column at 125% and
    more scaling and comes back "...".
    """
    column = COLUMNS.index("KUID")
    widest = max(
        five_st.table.fontMetrics().horizontalAdvance(five_st.table.item(row, column).text())
        for row in range(five_st.table.rowCount())
    )
    assert five_st.table.columnWidth(column) >= widest + 16


def test_a_sorted_row_still_knows_which_asset_it_shows(five_st):
    """Extraction goes by the asset, not by the row, so a sort cannot mix it up."""
    five_st.table.sortItems(1, Qt.SortOrder.DescendingOrder)
    top = five_st.table.item(0, 0).text()
    assert five_st.table.asset_at(0).kuid_text == top == "<kuid:303030:10092>"


def test_sorting_the_build_column_sorts_as_the_text_on_screen(five_st):
    five_st.table.sortItems(COL_BUILD)
    builds = [five_st.table.item(row, COL_BUILD).text() for row in range(five_st.table.rowCount())]
    assert builds == ["1.0", "1.0", "1.3", "1.3", "1.3"]


def test_typing_in_the_filter_box_leaves_only_matching_rows(five_st):
    five_st.filter_bar.filter_field.setText("track")
    assert [row for row in range(5) if not five_st.table.isRowHidden(row)] == [1, 3, 4]
    assert five_st.lbl_count.text() == "3 of 5 assets."


def test_the_filter_looks_in_every_column_by_default(five_st):
    five_st.filter_bar.filter_field.setText("scenery")
    assert five_st.lbl_count.text() == "2 of 5 assets."
    five_st.filter_bar.filter_field.setText("1950s")
    assert five_st.lbl_count.text() == "2 of 5 assets."  # only the Era column says it


def test_the_filter_does_not_care_about_letters(five_st):
    five_st.filter_bar.filter_field.setText("SCENERY")
    assert five_st.lbl_count.text() == "2 of 5 assets."


def test_apply_on_narrows_the_filter_to_the_picked_column(five_st):
    five_st.filter_bar.filter_field.setText("2000s")
    assert five_st.lbl_count.text() == "3 of 5 assets."  # only the Era column says it
    five_st.filter_bar.columns.setCurrentText("Username")
    assert five_st.lbl_count.text() == "0 of 5 assets."
    five_st.filter_bar.columns.setCurrentText("Era")
    assert five_st.lbl_count.text() == "3 of 5 assets."


def test_the_dropdown_offers_every_column_and_all_columns_first(five_st):
    items = [
        five_st.filter_bar.columns.itemText(index)
        for index in range(five_st.filter_bar.columns.count())
    ]
    assert items == ["All columns"] + list(GRID_COLUMNS)


def test_the_clear_button_empties_the_box_and_the_filter(five_st, qapp):
    from PyQt6.QtGui import QAction

    five_st.show()
    qapp.processEvents()
    five_st.filter_bar.filter_field.setText("no such asset")
    assert five_st.lbl_count.text() == "0 of 5 assets."
    # the X: Qt's built-in trailing clear button, present as the box's one action
    assert five_st.filter_bar.filter_field.isClearButtonEnabled()
    assert len(five_st.filter_bar.filter_field.findChildren(QAction)) == 1
    # what clicking it leaves behind - an empty box and the whole listing
    five_st.filter_bar.filter_field.clear()
    assert five_st.filter_bar.filter_field.text() == ""
    assert five_st.lbl_count.text() == "5 assets."


def test_the_filter_survives_adding_another_file(five_st):
    """New rows fall under the filter that is already written in the box."""
    five_st.filter_bar.filter_field.setText("scenery")
    five_st.open_paths([str(SAMPLES / "wozek lxd2.cdp")])  # a bogey
    wait_for_open(five_st)
    assert five_st.lbl_count.text() == "2 of 6 assets."


def test_clearing_the_listing_keeps_the_filter_written_in_the_box(five_st):
    five_st.filter_bar.filter_field.setText("track")
    five_st.close_all()
    assert five_st.filter_bar.filter_field.text() == "track"
    five_st.open_paths([str(SAMPLES / "5kuids.cdp")])
    wait_for_open(five_st)
    assert five_st.lbl_count.text() == "3 of 5 assets."


# ---------------------------------------------------------------------------
# the tree of opened files
# ---------------------------------------------------------------------------
def text_of(item):
    return item.text(0) if item is not None else None


def test_the_tree_starts_as_an_empty_root(window):
    root = window.file_tree.topLevelItem(0)
    assert text_of(root) == "All opened files"
    assert root.childCount() == 0


def test_the_tree_indents_its_levels_by_half_what_the_style_asks(window):
    """The names four levels down need the room the wide steps would take."""
    usual = QTreeWidget().indentation()
    assert window.file_tree.indentation() == usual // 2


def test_a_tree_names_an_archive_by_what_its_header_said(qapp):
    """The note the reader kept goes after the file's name, in brackets.

    A version 1 archive says which Trainz build wrote it, which is a fact about
    the file rather than about the assets inside it, and the tree is where a
    person looking at five open packs would want it.
    """
    tree = FileTree()
    tree.add_assets([
        Asset(kuid=Kuid("<kuid:1:2>"), source=Path("test.cmpa"), file_note="v1, b3.3"),
        Asset(kuid=Kuid("<kuid:1:3>"), source=Path("pack.cdp")),
    ])
    root = tree.topLevelItem(0)

    assert [text_of(root.child(row)) for row in range(root.childCount())] == [
        "test.cmpa (v1, b3.3)",
        "pack.cdp",
    ]


def test_every_opened_file_hangs_under_the_root_in_the_order_it_was_opened(five_st):
    five_st.open_paths([str(SAMPLES / "wozek lxd2.cdp")])
    wait_for_open(five_st)
    root = five_st.file_tree.topLevelItem(0)
    assert [text_of(root.child(i)) for i in range(root.childCount())] == [
        "5kuids.cdp",
        "wozek lxd2.cdp",
    ]


def test_each_file_branch_holds_its_assets_by_kuid(five_st):
    five_st.open_paths([str(SAMPLES / "wozek lxd2.cdp")])
    wait_for_open(five_st)
    bogey_branch = five_st.file_tree.topLevelItem(0).child(1)
    assert [text_of(bogey_branch.child(i)) for i in range(bogey_branch.childCount())] == [
        "<kuid:393457:13>"
    ]
    five_branch = five_st.file_tree.topLevelItem(0).child(0)
    assert [text_of(five_branch.child(i)) for i in range(five_branch.childCount())] == [
        "<kuid:303030:10091>",
        "<kuid:5699:3200131>",
        "<kuid:303030:10092>",
        "<kuid:5699:320014>",
        "<kuid:5699:223000>",
    ]


def test_a_pack_opened_afterwards_leaves_the_branches_already_opened(five_st):
    """The tree is added to as well: a branch somebody opened stays open.

    A rebuild would put every branch back shut and make every branch again,
    which is the work of the whole listing for the sake of the one pack that is
    new - and it would close what somebody had opened to look at.
    """
    first = five_st.file_tree.topLevelItem(0).child(0)
    first.setExpanded(True)  # opened by hand
    held = first.child(0)

    five_st.open_paths([str(SAMPLES / "wozek lxd2.cdp")])
    wait_for_open(five_st)

    assert first.isExpanded(), "the branch that was opened is still open"
    assert first.child(0) is held, "and holds the same asset branches, not new ones"
    fresh = five_st.file_tree.topLevelItem(0).child(1)
    assert text_of(fresh) == "wozek lxd2.cdp"
    assert not fresh.isExpanded(), "a pack that is new comes in shut"


def test_an_asset_branch_holds_its_folders_and_files_in_the_packs_order(five_st):
    five_st.open_paths([str(SAMPLES / "wozek lxd2.cdp")])
    wait_for_open(five_st)
    asset_branch = five_st.file_tree.topLevelItem(0).child(1).child(0)
    names = [text_of(asset_branch.child(i)) for i in range(asset_branch.childCount())]
    assert names == [
        "lxd2_shadow",
        "anim.kin",
        "wozek.texture.txt",
        "kolo.texture.txt",
        "hamulec.texture.txt",
        "hamulec.tga",
        "lxd2_bogey.im",
        "wozek_add.tga",
        "kolo.tga",
        "wozek.bmp",
    ]
    shadow = asset_branch.child(0)
    assert [text_of(shadow.child(i)) for i in range(shadow.childCount())] == [
        "lxd2_shadow.im",
        "black.texture.txt",
        "black.tga",
    ]


def test_an_opened_file_hangs_on_the_tree_shut(five_st):
    """A file's branch comes in closed: the assets are there, not on show.

    The window has read every asset in the pack to list them, so the tree could
    have unfolded all of them at once - and with a pack of a thousand assets,
    each holding a dozen files, that is a thousand branches dumped on the person
    who only wanted to know the pack was open.
    """
    root = five_st.file_tree.topLevelItem(0)
    assert root.isExpanded(), "the root stays open: it holds the names of the files"

    file_branch = branch(five_st, "5kuids.cdp")
    assert not file_branch.isExpanded()
    assert file_branch.childCount() == 5, "the five assets are there to be opened"


def test_opening_a_second_file_leaves_the_first_as_it_was_left(two_packs):
    """A branch somebody had opened stays open when another file is added.

    The tree is rebuilt from the listing every time a file is opened, so the way
    the earlier branches stood has to be carried over rather than reset - while
    the branch that is new still comes in shut.
    """
    branch(two_packs, "5kuids.cdp").setExpanded(True)

    two_packs.open_paths([str(SAMPLES / "sig_shunt.cdp2")])
    wait_for_open(two_packs)

    assert branch(two_packs, "5kuids.cdp").isExpanded()
    assert not branch(two_packs, "sig_shunt.cdp2").isExpanded()


def test_the_tree_empties_with_the_listing(five_st):
    five_st.close_all()
    root = five_st.file_tree.topLevelItem(0)
    assert root.childCount() == 0


def test_picking_an_assets_kuid_in_the_tree_selects_its_row(five_st):
    root = five_st.file_tree.topLevelItem(0)
    kuid_item = root.child(0).child(2)  # 5kuids.cdp, <kuid:303030:10092>
    assert kuid_item.text(0) == "<kuid:303030:10092>"
    five_st.file_tree.itemClicked.emit(kuid_item, 0)
    assert five_st.table.current_asset().kuid_text == "<kuid:303030:10092>"


def test_a_kuid_picked_in_the_tree_shows_a_filtered_out_row_again(five_st):
    five_st.filter_bar.filter_field.setText("track")
    root = five_st.file_tree.topLevelItem(0)
    kuid_item = root.child(0).child(0)  # a scenery asset, hidden by the filter
    five_st.file_tree.itemClicked.emit(kuid_item, 0)
    row = five_st.table.currentRow()
    assert not five_st.table.isRowHidden(row)
    assert five_st.table.item(row, COLUMNS.index("KUID")).text() == "<kuid:303030:10091>"


# ---------------------------------------------------------------------------
# "Filter files:" above the tree
# ---------------------------------------------------------------------------
def visible(item):
    """The names of an item's children that the filter has not tucked away."""
    return [
        text_of(item.child(row))
        for row in range(item.childCount())
        if not item.child(row).isHidden()
    ]


def test_the_two_boxes_say_which_half_of_the_window_each_one_reads(window):
    assert window.filter_bar.caption.text() == "Filter content:"
    assert window.tree_filter_bar.caption.text() == "Filter files:"


def test_the_files_filter_hides_the_file_it_does_not_name(five_st):
    five_st.open_paths([str(SAMPLES / "wozek lxd2.cdp")])
    wait_for_open(five_st)
    five_st.tree_filter_bar.filter_field.setText("5kuids")
    root = five_st.file_tree.topLevelItem(0)
    assert not root.child(0).isHidden()
    assert root.child(1).isHidden()
    assert not root.isHidden()  # the fixed root always stands


def test_naming_a_file_inside_an_asset_keeps_the_branch_to_it(five_st):
    five_st.open_paths([str(SAMPLES / "wozek lxd2.cdp")])
    wait_for_open(five_st)
    five_st.tree_filter_bar.filter_field.setText("lxd2_shadow.im")
    bogey = five_st.file_tree.topLevelItem(0).child(1).child(0)
    shadow = bogey.child(0)
    assert text_of(shadow) == "lxd2_shadow"
    assert not bogey.isHidden() and bogey.isExpanded()
    assert not shadow.isHidden() and shadow.isExpanded()
    assert visible(shadow) == ["lxd2_shadow.im"]
    assert visible(bogey) == ["lxd2_shadow"]


def test_naming_a_folder_keeps_everything_hanging_under_it(five_st):
    five_st.open_paths([str(SAMPLES / "wozek lxd2.cdp")])
    wait_for_open(five_st)
    five_st.tree_filter_bar.filter_field.setText("lxd2_shadow")
    bogey = five_st.file_tree.topLevelItem(0).child(1).child(0)
    assert visible(bogey) == ["lxd2_shadow"]
    assert visible(bogey.child(0)) == [
        "lxd2_shadow.im",
        "black.texture.txt",
        "black.tga",
    ]


def test_the_files_filter_hides_a_whole_asset_that_is_not_named(five_st):
    five_st.tree_filter_bar.filter_field.setText("303030")
    branch = five_st.file_tree.topLevelItem(0).child(0)
    assert visible(branch) == ["<kuid:303030:10091>", "<kuid:303030:10092>"]


def test_clearing_the_files_filter_bring_back_the_branches_as_they_were_opened(five_st):
    five_st.open_paths([str(SAMPLES / "wozek lxd2.cdp")])
    wait_for_open(five_st)
    bogey = five_st.file_tree.topLevelItem(0).child(1).child(0)
    bogey.setExpanded(True)  # opened by hand
    five_st.tree_filter_bar.filter_field.setText("black.tga")
    five_st.tree_filter_bar.filter_field.setText("")
    assert not bogey.isHidden()
    assert bogey.isExpanded()
    untouched = five_st.file_tree.topLevelItem(0).child(0).child(0)
    assert not untouched.isExpanded()  # never opened by hand, so still shut


def test_the_files_filter_applies_to_a_file_opened_after_it_was_written(five_st):
    five_st.tree_filter_bar.filter_field.setText("wozek")
    five_st.open_paths([str(SAMPLES / "wozek lxd2.cdp")])
    wait_for_open(five_st)
    root = five_st.file_tree.topLevelItem(0)
    assert root.child(0).isHidden()
    assert not root.child(1).isHidden()


def test_the_files_filter_leaves_the_listing_alone(five_st):
    five_st.tree_filter_bar.filter_field.setText("black.tga")
    assert five_st.table.rowCount() == 5
    assert not five_st.table.isRowHidden(0)
    assert five_st.lbl_count.text() == "5 assets."


# ---------------------------------------------------------------------------
# a pick in the tree narrows the listing to that file
# ---------------------------------------------------------------------------
@pytest.fixture
def two_packs(five_st):
    """A window with both samples open: the listing has six assets, two files."""
    five_st.open_paths([str(SAMPLES / "wozek lxd2.cdp")])
    wait_for_open(five_st)
    assert five_st.lbl_count.text() == "6 assets."
    return five_st


def branch(window, name):
    """The tree's branch for an opened file, by the name it shows."""
    root = window.file_tree.topLevelItem(0)
    for row in range(root.childCount()):
        if root.child(row).text(0) == name:
            return root.child(row)
    raise AssertionError(f"no branch called {name}")


def picked(window, item):
    """The window told a branch was clicked, as the tree does on a real click."""
    window.file_tree.itemClicked.emit(item, 0)


def test_picking_a_file_shows_only_that_files_assets(two_packs):
    picked(two_packs, branch(two_packs, "5kuids.cdp"))
    assert two_packs.lbl_count.text() == "5 of 6 assets."
    for row in range(two_packs.table.rowCount()):
        if not two_packs.table.isRowHidden(row):
            assert two_packs.table.asset_at(row).source.name == "5kuids.cdp"


def test_picking_the_other_file_shows_the_other_assets(two_packs):
    picked(two_packs, branch(two_packs, "wozek lxd2.cdp"))
    assert two_packs.lbl_count.text() == "1 of 6 assets."
    shown = [
        two_packs.table.asset_at(row).kuid_text
        for row in range(two_packs.table.rowCount())
        if not two_packs.table.isRowHidden(row)
    ]
    assert shown == ["<kuid:393457:13>"]


def test_picking_anything_under_a_file_narrows_to_that_file(two_packs):
    bogey = branch(two_packs, "wozek lxd2.cdp").child(0)
    picked(two_packs, bogey)  # the kuid itself
    assert two_packs.lbl_count.text() == "1 of 6 assets."
    picked(two_packs, branch(two_packs, "5kuids.cdp"))
    assert two_packs.lbl_count.text() == "5 of 6 assets."
    folder = branch(two_packs, "5kuids.cdp").child(1).child(0)  # the "b" folder
    assert folder.text(0) == "b"
    picked(two_packs, folder)
    assert two_packs.lbl_count.text() == "5 of 6 assets."
    picked(two_packs, folder.child(0))  # one file inside it
    assert two_packs.lbl_count.text() == "5 of 6 assets."


def test_picking_the_root_shows_every_opened_file_again(two_packs):
    picked(two_packs, branch(two_packs, "5kuids.cdp"))
    picked(two_packs, two_packs.file_tree.topLevelItem(0))
    assert two_packs.lbl_count.text() == "6 assets."
    assert not any(two_packs.table.isRowHidden(row) for row in range(6))


def test_picking_a_file_says_so_in_the_status_line(two_packs):
    picked(two_packs, branch(two_packs, "wozek lxd2.cdp"))
    assert two_packs.lbl_status.text() == "Showing only the assets from wozek lxd2.cdp."
    picked(two_packs, two_packs.file_tree.topLevelItem(0))
    assert two_packs.lbl_status.text() == "Showing all opened files."


def test_a_picked_file_and_a_written_filter_narrow_the_listing_together(two_packs):
    two_packs.filter_bar.filter_field.setText("track")
    assert two_packs.lbl_count.text() == "3 of 6 assets."
    picked(two_packs, branch(two_packs, "5kuids.cdp"))
    assert two_packs.lbl_count.text() == "3 of 6 assets."
    picked(two_packs, branch(two_packs, "wozek lxd2.cdp"))
    assert two_packs.lbl_count.text() == "0 of 6 assets."
    two_packs.filter_bar.filter_field.setText("bogey")
    assert two_packs.lbl_count.text() == "1 of 6 assets."


def test_a_picked_file_survives_a_sort(two_packs):
    picked(two_packs, branch(two_packs, "5kuids.cdp"))
    two_packs.table.sortItems(1)
    assert two_packs.lbl_count.text() == "5 of 6 assets."


def test_opening_a_file_bring_back_the_whole_listing(two_packs):
    """The pack just opened is the one the eyes want, so nothing is shut out."""
    picked(two_packs, branch(two_packs, "5kuids.cdp"))
    two_packs.open_paths([str(SAMPLES / "5kuids.cdp")])
    wait_for_open(two_packs)
    assert two_packs.lbl_count.text() == "11 assets."


def test_close_all_forgets_the_picked_file(two_packs):
    picked(two_packs, branch(two_packs, "5kuids.cdp"))
    two_packs.close_all()
    two_packs.open_paths([str(SAMPLES / "wozek lxd2.cdp")])
    wait_for_open(two_packs)
    assert two_packs.lbl_count.text() == "1 assets."


def test_picking_an_asset_selects_its_row_in_the_narrowed_listing(two_packs):
    bogey = branch(two_packs, "wozek lxd2.cdp").child(0)
    picked(two_packs, bogey)
    assert two_packs.table.current_asset().kuid_text == "<kuid:393457:13>"
    assert two_packs.lbl_count.text() == "1 of 6 assets."


# ---------------------------------------------------------------------------
# the same pack open twice: every kuid has a twin
# ---------------------------------------------------------------------------
@pytest.fixture
def same_pack_twice(window, tmp_path):
    """One pack opened under two names, so each kuid sits in two branches.

    That is what a download and its copy look like to the window: two files,
    each branch of the tree holding the same run of kuids, and two rows of the
    listing for every one of them.
    """
    twin = tmp_path / "New pack 2.cdp"
    twin.write_bytes((SAMPLES / "5kuids.cdp").read_bytes())
    window.open_paths([str(SAMPLES / "5kuids.cdp"), str(twin)])
    wait_for_open(window)
    assert window.lbl_count.text() == "10 assets."
    return window


def shown_assets(window) -> list[tuple[str, str]]:
    """Every row on screen: which file its asset came from, and its kuid."""
    return [
        (window.table.asset_at(row).source.name, window.table.asset_at(row).kuid_text)
        for row in range(window.table.rowCount())
        if not window.table.isRowHidden(row)
    ]


def test_the_second_copy_offers_only_its_own_assets(same_pack_twice):
    """Five of the ten, all of them the copy that was clicked on."""
    picked(same_pack_twice, branch(same_pack_twice, "New pack 2.cdp").child(0))

    assert same_pack_twice.lbl_count.text() == "5 of 10 assets."
    assert {name for name, _kuid in shown_assets(same_pack_twice)} == {"New pack 2.cdp"}


def test_a_kuid_of_the_second_copy_selects_the_copy_not_the_first_twin(same_pack_twice):
    """The row picked out belongs to the branch the cursor was on.

    A kuid met twice is not one row the tree can name by its text alone: the
    listing has to be asked which file the click stood under.
    """
    second = branch(same_pack_twice, "New pack 2.cdp")
    picked(same_pack_twice, second.child(2))

    chosen = [
        same_pack_twice.table.asset_at(index.row())
        for index in same_pack_twice.table.selectionModel().selectedRows()
    ]
    assert len(chosen) == 1
    assert chosen[0].source.name == "New pack 2.cdp"
    assert chosen[0].kuid_text == second.child(2).text(0)


def test_each_copy_keeps_its_own_row_when_its_kuid_is_picked(same_pack_twice):
    """Clicking through one branch and then the other moves between the twins."""
    first = branch(same_pack_twice, "5kuids.cdp")
    second = branch(same_pack_twice, "New pack 2.cdp")

    picked(same_pack_twice, first.child(0))
    assert same_pack_twice.table.current_asset().source.name == "5kuids.cdp"
    assert len(shown_assets(same_pack_twice)) == 5

    picked(same_pack_twice, second.child(0))
    assert same_pack_twice.table.current_asset().source.name == "New pack 2.cdp"
    assert len(shown_assets(same_pack_twice)) == 5


def test_a_right_click_on_a_kuid_of_the_second_copy_asks_about_that_copy(
    same_pack_twice, monkeypatch, qapp
):
    """The menu works on the asset the branch stands for, twin and all."""
    on_screen(same_pack_twice, qapp)
    second = branch(same_pack_twice, "New pack 2.cdp")
    tree = same_pack_twice.file_tree
    kuid_branch = second.child(1)

    where = branch_point(same_pack_twice, kuid_branch)
    items = menu_of(same_pack_twice, tree, where, monkeypatch)

    assert [asset.source.name for asset in items.assets] == ["New pack 2.cdp"]
    assert [asset.kuid_text for asset in items.assets] == [kuid_branch.text(0)]


def test_a_file_of_the_second_copy_unpacked_is_that_copy_s_file(
    same_pack_twice, monkeypatch, qapp
):
    """So is a click down among that asset's files, one branch deeper."""
    on_screen(same_pack_twice, qapp)
    second = branch(same_pack_twice, "New pack 2.cdp")
    texture = second.child(0).child(0)
    tree = same_pack_twice.file_tree

    where = branch_point(same_pack_twice, texture)
    items = menu_of(same_pack_twice, tree, where, monkeypatch)

    assert [request.asset.source.name for request in items.unpack.requests] == [
        "New pack 2.cdp"
    ]


def test_a_double_click_on_a_twin_s_row_opens_that_copy_s_branch(same_pack_twice, qapp):
    """The two directions have to agree, or the files on show are the other copy's.

    The row says which asset and which file; the branch that opens has to be the
    one hanging under that file, not the first one that spells the same kuid.
    """
    second = branch(same_pack_twice, "New pack 2.cdp")
    row = next(
        row
        for row in range(same_pack_twice.table.rowCount())
        if same_pack_twice.table.asset_at(row).source.name == "New pack 2.cdp"
    )

    double_click_row(same_pack_twice, row, qapp)

    opened = same_pack_twice.file_tree.currentItem()
    assert opened.text(0) == same_pack_twice.table.asset_at(row).kuid_text
    assert opened.parent() is second


# ---------------------------------------------------------------------------
# a double click on a row opens the tree to that asset
# ---------------------------------------------------------------------------
def double_click_row(window, row: int, qapp) -> None:
    """Two clicks on one row of the listing, as a person gives them.

    The press and the release go first: the listing only answers a second click
    on a row it has already been pressed once, so a lone double-click event is
    turned away and nothing would happen here.
    """
    on_screen(window, qapp)
    at = row_point(window, row)
    for event in (QTest.mousePress, QTest.mouseRelease, QTest.mouseDClick):
        event(window.table.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at)
    qapp.processEvents()


def kuid_branch(window, kuid_text: str):
    """The tree's branch of one asset's kuid, whichever file it came from."""
    root = window.file_tree.topLevelItem(0)
    for row in range(root.childCount()):
        file_item = root.child(row)
        for child_row in range(file_item.childCount()):
            if file_item.child(child_row).text(0) == kuid_text:
                return file_item.child(child_row)
    raise AssertionError(f"no branch for {kuid_text}")


def test_a_double_click_on_a_row_opens_that_asset_s_branch(five_st, qapp, picks):
    """The tree answers what the asset holds; no name is asked for.

    The row has already said which asset is meant, so the second click is not
    a quicker way to write one out.
    """
    branch = kuid_branch(five_st, "<kuid:5699:3200131>")
    assert not branch.isExpanded()

    double_click_row(five_st, 1, qapp)

    assert branch.isExpanded()
    assert five_st.file_tree.currentItem() is branch
    assert visible(branch), "every file the asset holds is in sight"
    assert picks.asked == [], "a double click asks for nothing"
    assert not five_st.run_kind, "and starts no extraction"


def test_a_double_click_opens_the_folders_under_the_asset_as_well(five_st, qapp):
    """A folder shut inside the asset is opened too, not just the asset."""
    five_st.open_paths([str(SAMPLES / "wozek lxd2.cdp")])
    wait_for_open(five_st)
    bogey = kuid_branch(five_st, "<kuid:393457:13>")
    folder = bogey.child(0)
    assert text_of(folder) == "lxd2_shadow"

    double_click_row(five_st, 5, qapp)

    assert bogey.isExpanded()
    assert folder.isExpanded()
    assert visible(folder) == ["lxd2_shadow.im", "black.texture.txt", "black.tga"]


def test_a_double_click_opens_the_branch_of_the_pack_the_row_came_from(two_packs, qapp):
    """The same kuid in two packs still lands on the right branch."""
    double_click_row(two_packs, 5, qapp)

    opened = two_packs.file_tree.currentItem()
    assert text_of(opened) == "<kuid:393457:13>"
    assert text_of(opened.parent()) == "wozek lxd2.cdp"


def test_a_double_click_leaves_the_listing_as_it_was(two_packs, qapp):
    """Picking the branch in the tree is not picking a file in the listing."""
    double_click_row(two_packs, 0, qapp)

    assert two_packs.lbl_count.text() == "6 assets."
    assert not any(two_packs.table.isRowHidden(row) for row in range(6))
    assert two_packs.table.current_asset().kuid_text == "<kuid:303030:10091>"


def test_a_double_click_shows_a_branch_the_filter_had_tucked_away(five_st, qapp):
    """The filter is put aside for the asset somebody asked to see..."""
    five_st.tree_filter_bar.filter_field.setText("lxd2")
    branch = kuid_branch(five_st, "<kuid:303030:10091>")
    assert branch.isHidden()

    double_click_row(five_st, 0, qapp)

    assert not branch.isHidden() and branch.isExpanded()
    assert visible(branch), "and so are the files under it"


def test_clearing_the_filter_shuts_what_a_double_click_opened(five_st, qapp):
    """...and only for as long as the filter stays written."""
    five_st.tree_filter_bar.filter_field.setText("lxd2")
    double_click_row(five_st, 0, qapp)
    branch = kuid_branch(five_st, "<kuid:303030:10091>")

    five_st.tree_filter_bar.filter_field.setText("")

    assert not branch.isExpanded(), "the tree goes back to how it stood before"


# ---------------------------------------------------------------------------
# the clipboard
# ---------------------------------------------------------------------------
def test_the_kuid_list_goes_on_the_clipboard(five_st, qapp):
    five_st.copy_kuid_list()
    assert qapp.clipboard().text() == (
        "<kuid:303030:10091>,<kuid:5699:3200131>,<kuid:303030:10092>,"
        "<kuid:5699:320014>,<kuid:5699:223000>"
    )
    assert "Copied the kuid list" in five_st.lbl_status.text()


def test_the_asset_list_goes_on_the_clipboard(five_st, qapp):
    five_st.copy_asset_list()
    lines = qapp.clipboard().text().splitlines()
    assert len(lines) == 5
    assert lines[0] == "<kuid:303030:10091> Al_trava_1"


def test_one_asset_can_be_copied_on_its_own(five_st, qapp):
    five_st.table.setCurrentCell(0, 0)

    five_st.copy_kuid()
    assert qapp.clipboard().text() == "<kuid:303030:10091>"

    five_st._copy_line()
    assert qapp.clipboard().text() == "<kuid:303030:10091> Al_trava_1"

    five_st._copy_rows()
    assert qapp.clipboard().text().startswith("<kuid:303030:10091>,Al_trava_1,#303030,scenery,")


def test_copying_with_nothing_selected_says_so(five_st, qapp):
    qapp.clipboard().setText("left alone")
    five_st.copy_kuid()
    assert qapp.clipboard().text() == "left alone"
    assert "No asset is selected" in five_st.lbl_status.text()


# ---------------------------------------------------------------------------
# the CSV export
# ---------------------------------------------------------------------------
def csv_header(path: Path) -> list[str]:
    """The columns of a CSV file this program wrote, in order."""
    return list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"))))[0]


def test_the_listing_is_written_to_the_name_the_dialog_gave(five_st, picks, tmp_path):
    target = tmp_path / "assets.csv"
    picks.choose = [str(target)]
    five_st.export_all_details()

    written = target.read_bytes().decode("utf-8")
    assert written.startswith("KUID,Username,Author,Kind")
    assert written.count("\r\n") == 6
    assert "<kuid:303030:10091>" in written


def test_the_export_dialog_starts_in_the_folder_of_the_file_that_was_opened(
    five_st, picks, tmp_path
):
    target = tmp_path / "assets.csv"
    picks.choose = [str(target)]
    five_st.export_all_details()

    which, title, started_at, _ = picks.asked[0]
    assert (which, title) == ("save", "Export Asset details...")
    assert Path(started_at).parent == SAMPLES
    assert started_at.endswith("assets.csv")


def test_an_export_to_a_folder_that_refuses_the_file_says_so(five_st, picks, said, tmp_path):
    in_the_way = tmp_path / "in-the-way"
    in_the_way.mkdir()
    picks.choose = [str(in_the_way)]
    five_st.export_all_details()

    assert said and said[0][0] == "warning"
    assert "Could not write" in five_st.lbl_status.text()


def test_a_cancelled_export_writes_nothing(five_st, picks, tmp_path):
    picks.choose = [""]
    five_st.export_all_details()
    assert list(tmp_path.iterdir()) == []


def test_exporting_an_empty_listing_says_there_is_nothing_to_export(window, picks, tmp_path):
    picks.choose = [str(tmp_path / "assets.csv")]
    window.export_all_details()
    assert not (tmp_path / "assets.csv").exists()
    assert "nothing to export" in window.lbl_status.text()


def test_one_open_pack_is_written_without_the_filename_column(five_st, picks, tmp_path):
    """One pack in the file, and the column would say the same on every line."""
    target = tmp_path / "assets.csv"
    picks.choose = [str(target)]
    five_st.export_all_details()

    assert csv_header(target) == list(GRID_COLUMNS)


def test_two_open_packs_are_written_with_the_filename_column(two_packs, picks, tmp_path):
    """More than one pack in the file, and a row needs saying where it came from."""
    target = tmp_path / "assets.csv"
    picks.choose = [str(target)]
    two_packs.export_all_details()

    assert csv_header(target) == list(COLUMNS)
    rows = list(csv.reader(io.StringIO(target.read_text(encoding="utf-8"))))[1:]
    # the column is the path the pack was opened from, which is as long as the
    # folder it happened to sit in, so only its last part can be predicted here
    assert {Path(row[-1]).name for row in rows} == {"5kuids.cdp", "wozek lxd2.cdp"}


def test_the_filename_column_follows_the_file_not_the_choice_of_menu(
    two_packs, picks, tmp_path
):
    """Ctrl+E, the File menu and the Assets menu all ask the same question.

    The Assets menu is asked about a run of rows, and those rows came from two
    packs, so the column goes in there too.
    """
    choose_rows(two_packs, 0, 5)
    target = tmp_path / "via_assets.csv"
    picks.choose = [str(target)]
    asset_item(two_packs, "Export Asset details...").trigger()

    assert csv_header(target) == list(COLUMNS)


# ---------------------------------------------------------------------------
# the statistics window
# ---------------------------------------------------------------------------
def stats_assets() -> list[Asset]:
    """A handful of assets whose answers make every graph say something."""
    return [
        Asset(
            kuid=Kuid("<kuid:474195:10010>"),
            username="Deltic",
            author_name="VVMM",
            kind="traincar",
            category_class="Locomotive",
            trainz_build=2.4,
            category_region="UK",
            category_era="1960s",
        ),
        Asset(
            kuid=Kuid("<kuid:474195:10011>"),
            username="Deltic 2",
            author_name="VVMM",
            kind="traincar",
            category_class="Locomotive",
            trainz_build=2.4,
            category_region="UK",
            category_era="1960s",
        ),
        Asset(
            kuid=Kuid("<kuid:5699:223000>"),
            username="Wagon",
            kind="traincar",
            category_class="Wagon",
            trainz_build=3.5,
            category_region="Poland",
            category_era="1970s",
        ),
        Asset(
            kuid=Kuid("<kuid:303030:10091>"),
            username="Station",
            kind="scenery",
            trainz_build=1.3,
            category_era="1950s",
        ),
        Asset(
            kuid=Kuid("<kuid:-1:100001>"),
            username="Tree",
            kind="scenery",
            trainz_build=1.3,
        ),
    ]


def test_statistics_group_assets_by_each_answer():
    counts = dict(statistics_counts(stats_assets()))

    assert counts["By Author"] == [
        ("VVMM", 2),
        ("#303030", 1),
        ("#5699", 1),
        ("Auran", 1),
    ]
    assert counts["By Kind"] == [("traincar", 3), ("scenery", 2)]
    assert counts["By Class"] == [("Locomotive", 2), ("N/A", 2), ("Wagon", 1)]
    assert counts["By Region"] == [("N/A", 2), ("UK", 2), ("Poland", 1)]
    assert counts["By Era"] == [("1960s", 2), ("1950s", 1), ("1970s", 1), ("N/A", 1)]


def test_region_and_era_lists_count_an_asset_in_every_named_group():
    assets = [
        Asset(
            kuid=Kuid("<kuid:474195:10010>"),
            username="Deltic",
            kind="traincar",
            category_region="UK; Poland ;UK",
            category_era="1950s; 1960s ;",
        ),
        Asset(
            kuid=Kuid("<kuid:5699:223000>"),
            username="Wagon",
            kind="traincar",
            category_region="Poland",
            category_era="1950s",
        ),
        Asset(
            kuid=Kuid("<kuid:-1:100001>"),
            username="Tree",
            kind="scenery",
            category_region=" ; ",
            category_era="",
        ),
    ]

    counts = dict(statistics_counts(assets))

    assert counts["By Region"] == [("Poland", 2), ("N/A", 1), ("UK", 1)]
    assert counts["By Era"] == [("1950s", 2), ("1960s", 1), ("N/A", 1)]


def test_a_statistics_bar_matches_only_the_assets_that_made_it():
    track = Asset(kuid=Kuid("<kuid:1:1>"), kind="track", category_era="1960s")
    trackmarker = Asset(kuid=Kuid("<kuid:1:2>"), kind="trackmarker")
    listed = Asset(
        kuid=Kuid("<kuid:1:3>"),
        kind="scenery",
        category_region="UK; Poland",
        category_era="",
    )

    assert asset_matches("By Kind", "track", track)
    assert not asset_matches("By Kind", "track", trackmarker)
    assert asset_matches("By Region", "Poland", listed)
    assert asset_matches("By Region", "UK", listed)
    assert not asset_matches("By Region", "France", listed)
    assert asset_matches("By Era", "N/A", listed)
    assert not asset_matches("By Era", "N/A", track)


def test_double_clicking_a_statistics_bar_filters_every_opened_file(two_packs, qapp):
    on_screen(two_packs, qapp)
    first_file = branch(two_packs, "5kuids.cdp")
    two_packs.file_tree.setCurrentItem(first_file)
    picked(two_packs, first_file)
    assert two_packs.lbl_count.text() == "5 of 6 assets."

    two_packs.show_statistics()
    qapp.processEvents()
    box = two_packs.statistics
    try:
        assert box is not None
        assert (
            box.hint.text()
            == "Double-click any bar to filter the assets with the property."
        )
        box.tabs.setCurrentIndex(1)
        chart = box.current_chart()
        chart.repaint()
        index = [label for label, _count in chart.counts()].index("scenery")
        bar = chart._bars[index]

        QTest.mouseDClick(
            chart,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            bar.center().toPoint(),
        )
        qapp.processEvents()

        assert two_packs.file_tree.currentItem() is two_packs.file_tree.topLevelItem(0)
        assert two_packs.table.file_filter == ""
        assert two_packs.filter_bar.columns.currentText() == "Kind"
        assert two_packs.filter_bar.filter_field.text() == "scenery"
        assert two_packs.lbl_count.text() == "2 of 6 assets."
        assert box.isVisible()

        clear_button = two_packs.filter_bar.filter_field.findChild(QToolButton)
        assert clear_button is not None
        assert clear_button.isVisible()
        clear_button.click()
        qapp.processEvents()
        assert two_packs.filter_bar.filter_field.text() == ""
        assert two_packs.lbl_count.text() == "6 assets."
    finally:
        box.close()


def test_builds_are_ordered_by_number_rather_than_by_count():
    counts = dict(statistics_counts(stats_assets()))

    assert counts["By Build"] == [("1.3", 2), ("2.4", 2), ("3.5", 1)]


def test_the_statistics_window_has_a_graph_under_each_tab(qapp):
    dialog = StatisticsDialog(stats_assets())
    try:
        assert [dialog.tabs.tabText(i) for i in range(dialog.tabs.count())] == [
            "By Author",
            "By Kind",
            "By Class",
            "By Build",
            "By Region",
            "By Era",
        ]
        dialog.tabs.setCurrentIndex(1)
        assert dialog.current_title() == "By Kind"
        assert dialog.current_chart().counts() == [("traincar", 3), ("scenery", 2)]
    finally:
        dialog.close()


def test_short_answer_tabs_keep_their_labels_straight(qapp):
    dialog = StatisticsDialog(stats_assets())
    try:
        across = {
            dialog.tabs.tabText(index): chart._horizontal_labels
            for index, chart in enumerate(dialog.charts)
        }
        assert across == {
            "By Author": False,
            "By Kind": False,
            "By Class": True,
            "By Build": True,
            "By Region": True,
            "By Era": True,
        }
    finally:
        dialog.close()


def test_every_statistics_label_is_drawn_even_when_the_bars_are_squeezed(qapp):
    assets = [
        Asset(
            kuid=Kuid(f"<kuid:{474000 + index}:10010>"),
            username=f"Asset {index}",
            kind="scenery",
        )
        for index in range(60)
    ]
    dialog = StatisticsDialog(assets)
    dialog.resize(560, 400)
    dialog.show()
    qapp.processEvents()
    chart = dialog.current_chart()
    try:
        assert len(chart.counts()) == 60
        chart.repaint()
        assert len(chart._labels_drawn) == 60
        assert all(chart._labels_drawn)
    finally:
        dialog.close()


def test_the_statistics_window_has_minimise_and_maximise_controls(qapp):
    dialog = StatisticsDialog(stats_assets())
    try:
        flags = dialog.windowFlags()
        assert flags & Qt.WindowType.WindowMinimizeButtonHint
        assert flags & Qt.WindowType.WindowMaximizeButtonHint
        assert flags & Qt.WindowType.WindowCloseButtonHint
    finally:
        dialog.close()


def test_hovering_a_statistics_bar_names_it(qapp):
    dialog = StatisticsDialog(stats_assets())
    dialog.resize(800, 600)
    dialog.show()
    qapp.processEvents()
    chart = dialog.current_chart()
    try:
        assert chart._bars
        QTest.mouseMove(chart, chart._bars[0].center().toPoint())
        qapp.processEvents()
        assert chart.toolTip() == "VVMM: 2 assets"
    finally:
        dialog.close()


def test_the_statistics_graph_fits_the_window_as_it_is_resized(qapp):
    dialog = StatisticsDialog(stats_assets())
    dialog.resize(1000, 650)
    dialog.show()
    qapp.processEvents()
    chart = dialog.current_chart()
    try:
        assert dialog.tabs.widget(0) is chart
        wide = chart.width()
        chart.repaint()
        assert wide > 500
        assert all(0 <= bar.left() and bar.right() <= wide for bar in chart._bars)

        dialog.resize(560, 400)
        qapp.processEvents()
        chart.repaint()
        narrow = chart.width()
        assert narrow < wide
        assert narrow <= dialog.tabs.width()
        assert all(0 <= bar.left() and bar.right() <= narrow for bar in chart._bars)
    finally:
        dialog.close()


def test_the_statistics_data_is_written_as_the_graph_is_drawn(qapp, picks, tmp_path):
    dialog = StatisticsDialog(stats_assets(), None, str(tmp_path))
    target = tmp_path / "statistics-by-kind.csv"
    picks.choose = [str(target)]
    try:
        dialog.tabs.setCurrentIndex(1)
        dialog.export_data()
    finally:
        dialog.close()

    assert (picks.asked[0][0], picks.asked[0][1]) == ("save", "Export data...")
    assert Path(picks.asked[0][2]).parent == tmp_path
    assert Path(picks.asked[0][2]).name == "statistics-by-kind.csv"
    rows = list(csv.reader(io.StringIO(target.read_text(encoding="utf-8"))))
    assert rows == [["Category", "Count"], ["traincar", "3"], ["scenery", "2"]]


def test_the_statistics_csv_is_what_another_program_needs():
    text = counts_csv_text([("traincar", 3), ("scenery", 2)])

    assert text == "Category,Count\r\ntraincar,3\r\nscenery,2\r\n"


def test_the_statistics_graph_is_saved_at_the_size_on_screen(qapp, picks, tmp_path):
    dialog = StatisticsDialog(stats_assets(), None, str(tmp_path))
    dialog.resize(800, 600)
    dialog.show()
    qapp.processEvents()
    target = tmp_path / "statistics-by-author.png"
    picks.choose = [str(target)]
    try:
        dialog.export_graph()
        chart = dialog.current_chart()
        width, height = chart.width(), chart.height()
    finally:
        dialog.close()

    written = target.read_bytes()
    assert written.startswith(b"\x89PNG\r\n\x1a\n")
    assert struct.unpack(">II", written[16:24]) == (width, height)
    assert f"Wrote {target}." in dialog.status.text()


def test_a_cancelled_statistics_export_writes_nothing(qapp, picks, tmp_path):
    dialog = StatisticsDialog(stats_assets(), None, str(tmp_path))
    picks.choose = [""]
    try:
        dialog.export_data()
        dialog.export_graph()
    finally:
        dialog.close()

    assert list(tmp_path.iterdir()) == []


def test_the_tools_menu_graphs_every_asset_even_the_hidden_rows(
    five_st, monkeypatch, qapp
):
    five_st.filter_bar.filter_field.setText("303030")
    qapp.processEvents()
    assert five_st.table.rowCount() == 5
    assert any(five_st.table.isRowHidden(row) for row in range(5))

    seen = {}
    monkeypatch.setattr(
        StatisticsDialog,
        "show",
        lambda box: seen.update(assets=list(box.charts[0].counts()), tabs=box.tabs.count()),
    )
    window_menu(five_st, "Tools").actions()[0].trigger()

    assert seen["tabs"] == 6
    assert sum(count for _, count in seen["assets"]) == 5


def test_finding_duplicate_assets_lists_every_copy_across_the_opened_files(
    two_packs, qapp
):
    on_screen(two_packs, qapp)
    two_packs.open_paths([str(SAMPLES / "5kuids.cdp")])
    wait_for_open(two_packs)
    assert two_packs.table.rowCount() == 11
    picked(two_packs, branch(two_packs, "wozek lxd2.cdp"))
    assert two_packs.lbl_count.text() == "1 of 11 assets."

    menu_item(two_packs, "Tools", "Find duplicate assets").trigger()
    qapp.processEvents()

    assert two_packs.file_tree.currentItem() is two_packs.file_tree.topLevelItem(0)
    assert two_packs.filter_bar.columns.currentText() == "KUID"
    assert two_packs.filter_bar.filter_field.text() == "Duplicate KUIDs"
    assert two_packs.lbl_count.text() == "10 of 11 assets."
    assert "10 assets with duplicate kuids" in two_packs.lbl_status.text()
    shown = [
        two_packs.table.asset_at(row).kuid_text
        for row in range(two_packs.table.rowCount())
        if not two_packs.table.isRowHidden(row)
    ]
    assert len(shown) == 10
    assert len(set(shown)) == 5
    assert "<kuid:393457:13>" not in shown
    assert shown == sorted(shown, key=str.casefold)
    header = two_packs.table.horizontalHeader()
    assert header.sortIndicatorSection() == COL_KUID
    assert header.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder

    clear_button = two_packs.filter_bar.filter_field.findChild(QToolButton)
    assert clear_button is not None
    assert clear_button.isVisible()
    clear_button.click()
    qapp.processEvents()
    assert two_packs.filter_bar.filter_field.text() == ""
    assert two_packs.lbl_count.text() == "11 assets."


def test_finding_duplicate_assets_says_when_there_are_none_and_keeps_up(
    five_st, qapp
):
    menu_item(five_st, "Tools", "Find duplicate assets").trigger()
    qapp.processEvents()
    assert five_st.lbl_count.text() == "0 of 5 assets."
    assert five_st.lbl_status.text() == "No duplicate kuids found."

    five_st.open_paths([str(SAMPLES / "5kuids.cdp")])
    wait_for_open(five_st)
    qapp.processEvents()
    assert five_st.lbl_count.text() == "10 assets."


def test_finding_versions_lists_one_asset_written_two_ways(window, qapp):
    """A kuid and a kuid2 of the one class are that asset in two versions.

    Two copies of one version do not count - the duplicate command lists those -
    and an asset on its own does not either.  The listing starts narrowed to one
    file, which is how to tell that the versions are looked for among every
    opened pack.
    """
    on_screen(window, qapp)
    window.table.set_assets(
        [
            Asset(kuid=Kuid("<kuid:123:1234>"), source=Path("first.cdp")),
            Asset(kuid=Kuid("<kuid2:123:1234:2>"), source=Path("second.cdp")),
            Asset(kuid=Kuid("<kuid2:333:444:6>"), source=Path("second.cdp")),
            Asset(kuid=Kuid("<kuid:333:444:127>"), source=Path("third.cdp")),
            Asset(kuid=Kuid("<kuid:555:555>"), source=Path("third.cdp")),
            Asset(kuid=Kuid("<kuid:777:777>"), source=Path("first.cdp")),
            Asset(kuid=Kuid("<kuid:777:777>"), source=Path("second.cdp")),
        ]
    )
    window.table.set_file_filter(str(Path("second.cdp")))
    window.show_count()
    assert window.lbl_count.text() == "3 of 7 assets."

    menu_item(window, "Tools", "Find assets with multiple versions").trigger()
    qapp.processEvents()

    assert window.file_tree.currentItem() is window.file_tree.topLevelItem(0)
    assert window.filter_bar.columns.currentText() == "KUID"
    assert window.filter_bar.filter_field.text() == "Multiple versions"
    assert window.lbl_count.text() == "4 of 7 assets."
    assert "4 assets with more than one version" in window.lbl_status.text()
    shown = [
        window.table.asset_at(row).kuid_text
        for row in range(window.table.rowCount())
        if not window.table.isRowHidden(row)
    ]
    assert shown == [
        "<kuid2:123:1234:2>",
        "<kuid2:333:444:127>",
        "<kuid2:333:444:6>",
        "<kuid:123:1234>",
    ]

    clear_button = window.filter_bar.filter_field.findChild(QToolButton)
    assert clear_button is not None
    assert clear_button.isVisible()
    clear_button.click()
    qapp.processEvents()
    assert window.filter_bar.filter_field.text() == ""
    assert window.lbl_count.text() == "7 assets."


def test_two_copies_of_one_kuid_are_not_two_versions_of_it(two_packs, qapp):
    """The two commands ask different questions about the same listing.

    The sample opened twice holds every kuid twice over, always at the same
    version, so the duplicate command fills the listing while the version
    command finds nothing to say.
    """
    two_packs.open_paths([str(SAMPLES / "5kuids.cdp")])
    wait_for_open(two_packs)
    assert two_packs.lbl_count.text() == "11 assets."

    menu_item(two_packs, "Tools", "Find assets with multiple versions").trigger()
    qapp.processEvents()
    assert two_packs.lbl_count.text() == "0 of 11 assets."
    assert two_packs.lbl_status.text() == "No assets with multiple versions found."

    menu_item(two_packs, "Tools", "Find duplicate assets").trigger()
    qapp.processEvents()
    assert two_packs.filter_bar.filter_field.text() == "Duplicate KUIDs"
    assert two_packs.lbl_count.text() == "10 of 11 assets."


def test_the_versions_view_notices_an_asset_that_arrives_later(window, qapp):
    """Another pack can make an old row the second version of itself."""
    window.table.set_assets(
        [
            Asset(kuid=Kuid("<kuid:123:1234>"), source=Path("first.cdp")),
            Asset(kuid=Kuid("<kuid:555:555>"), source=Path("first.cdp")),
        ]
    )
    menu_item(window, "Tools", "Find assets with multiple versions").trigger()
    qapp.processEvents()
    assert window.lbl_count.text() == "0 of 2 assets."
    assert window.lbl_status.text() == "No assets with multiple versions found."

    window.table.add_assets(
        [Asset(kuid=Kuid("<kuid2:555:555:4>"), source=Path("second.cdp"))]
    )
    window.show_count()
    qapp.processEvents()
    assert window.lbl_count.text() == "2 of 3 assets."
    shown = {
        window.table.asset_at(row).kuid_text
        for row in range(window.table.rowCount())
        if not window.table.isRowHidden(row)
    }
    assert shown == {"<kuid:555:555>", "<kuid2:555:555:4>"}


def test_finding_conflicting_assets_lists_the_copies_that_disagree(window, qapp):
    """One kuid, two different assets wearing it.

    Two copies that say the same thing about themselves are only the same asset
    twice over, which is the duplicate command's business; a kuid on its own has
    nothing to disagree with.
    """
    on_screen(window, qapp)
    window.table.set_assets(
        [
            Asset(
                kuid=Kuid("<kuid:123:1234>"),
                source=Path("first.cdp"),
                username="Al_trava_1",
                description="A bridge",
            ),
            Asset(
                kuid=Kuid("<kuid:123:1234>"),
                source=Path("second.cdp"),
                username="Al_trava_1",
                description="A different bridge",
            ),
            Asset(kuid=Kuid("<kuid:555:555>"), source=Path("first.cdp"), username="same"),
            Asset(kuid=Kuid("<kuid:555:555>"), source=Path("second.cdp"), username="same"),
            Asset(kuid=Kuid("<kuid:777:777>"), source=Path("third.cdp"), username="alone"),
        ]
    )

    menu_item(window, "Tools", "Find conflicting assets").trigger()
    qapp.processEvents()

    assert window.file_tree.currentItem() is window.file_tree.topLevelItem(0)
    assert window.filter_bar.columns.currentText() == "KUID"
    assert window.filter_bar.filter_field.text() == "Conflicting assets"
    assert window.lbl_count.text() == "2 of 5 assets."
    assert "2 assets with conflicting copies" in window.lbl_status.text()
    shown = [
        window.table.item(row, COL_KUID).text()
        for row in range(window.table.rowCount())
        if not window.table.isRowHidden(row)
    ]
    assert shown == ["<kuid:123:1234>", "<kuid:123:1234>"]

    clear_button = window.filter_bar.filter_field.findChild(QToolButton)
    assert clear_button is not None
    assert clear_button.isVisible()
    clear_button.click()
    qapp.processEvents()
    assert window.filter_bar.filter_field.text() == ""
    assert window.lbl_count.text() == "5 assets."


@pytest.mark.parametrize(
    "field,value",
    [
        ("username", "another name"),
        ("kind", "train"),
        ("category_class", "locomotive"),
        ("trainz_build", 3.6),
        ("category_region", "Australia"),
        ("category_era", "1960s"),
        ("description", "Something else entirely"),
    ],
)
def test_any_other_column_saying_something_else_is_a_conflict(
    window, qapp, field, value
):
    """The comparison runs down the listing, not just the kuid."""
    agrees = {
        "username": "Al_trava_1",
        "kind": "track",
        "category_class": "track",
        "trainz_build": 3.9,
        "category_region": "Europe",
        "category_era": "1940s",
        "description": "A catenary bridge",
    }
    window.table.set_assets(
        [
            Asset(kuid=Kuid("<kuid:123:1234>"), source=Path("first.cdp"), **agrees),
            Asset(
                kuid=Kuid("<kuid:123:1234>"),
                source=Path("second.cdp"),
                **{**agrees, field: value},
            ),
        ]
    )

    menu_item(window, "Tools", "Find conflicting assets").trigger()
    qapp.processEvents()

    assert window.lbl_count.text() == "2 assets."
    assert window.lbl_status.text() == "Showing 2 assets with conflicting copies."


def test_an_author_name_found_for_one_copy_is_not_a_conflict(window, qapp):
    """Author is the kuid's user id, so it cannot fall out with itself."""
    window.table.set_assets(
        [
            Asset(kuid=Kuid("<kuid:123:1234>"), source=Path("first.cdp"), username="bridge"),
            Asset(
                kuid=Kuid("<kuid:123:1234>"),
                source=Path("second.cdp"),
                username="bridge",
                author_name="Joe Bloggs",
            ),
        ]
    )

    menu_item(window, "Tools", "Find conflicting assets").trigger()
    qapp.processEvents()

    assert window.lbl_count.text() == "0 of 2 assets."
    assert window.lbl_status.text() == "No conflicting assets found."


def test_every_copy_of_a_conflicting_kuid_is_listed(window, qapp):
    """The copies that agree come along too, to be compared with the one that does not."""
    window.table.set_assets(
        [
            Asset(kuid=Kuid("<kuid:123:1234>"), source=Path("first.cdp"), kind="track"),
            Asset(kuid=Kuid("<kuid:123:1234>"), source=Path("second.cdp"), kind="track"),
            Asset(kuid=Kuid("<kuid:123:1234>"), source=Path("third.cdp"), kind="train"),
        ]
    )

    menu_item(window, "Tools", "Find conflicting assets").trigger()
    qapp.processEvents()

    assert window.lbl_count.text() == "3 assets."


def test_the_same_pack_opened_twice_is_a_duplicate_and_not_a_conflict(
    two_packs, qapp
):
    """Reading one file twice changes nothing about the assets it holds."""
    two_packs.open_paths([str(SAMPLES / "5kuids.cdp")])
    wait_for_open(two_packs)
    assert two_packs.lbl_count.text() == "11 assets."

    menu_item(two_packs, "Tools", "Find conflicting assets").trigger()
    qapp.processEvents()
    assert two_packs.lbl_count.text() == "0 of 11 assets."
    assert two_packs.lbl_status.text() == "No conflicting assets found."

    menu_item(two_packs, "Tools", "Find duplicate assets").trigger()
    qapp.processEvents()
    assert two_packs.lbl_count.text() == "10 of 11 assets."


def test_the_statistics_window_does_not_block_the_main_window(five_st, qapp):
    five_st.show()
    qapp.processEvents()
    five_st.show_statistics()
    qapp.processEvents()
    box = five_st.statistics
    try:
        assert box is not None
        assert box.isVisible()
        assert not box.isModal()
        assert box.windowModality() == Qt.WindowModality.NonModal
        assert five_st.isEnabled()
    finally:
        box.close()
        qapp.processEvents()

    assert five_st.statistics is None


def test_closing_the_main_window_closes_the_statistics_window(five_st, qapp):
    five_st.show()
    qapp.processEvents()
    five_st.show_statistics()
    qapp.processEvents()
    box = five_st.statistics
    assert box is not None

    five_st.close()
    qapp.processEvents()

    assert not box.isVisible()


def test_statistics_of_an_empty_listing_says_there_is_nothing(window):
    window.show_statistics()

    assert "nothing to show statistics for" in window.lbl_status.text()


def test_one_file_s_branch_is_written_without_the_filename_column(
    two_packs, monkeypatch, qapp, picks, tmp_path
):
    """A branch is one pack, however many packs are open beside it."""
    on_screen(two_packs, qapp)
    target = tmp_path / "one_pack.csv"
    picks.choose = [str(target)]
    items = menu_of(
        two_packs, two_packs.file_tree, branch_point(two_packs, branch(two_packs, "5kuids.cdp")), monkeypatch
    )

    press(items, "Export Asset details...")

    assert csv_header(target) == list(GRID_COLUMNS)


def test_the_root_of_the_tree_is_written_with_the_filename_column(
    two_packs, monkeypatch, qapp, picks, tmp_path
):
    """The root is every opened pack, so its listing says which is which."""
    on_screen(two_packs, qapp)
    target = tmp_path / "all_packs.csv"
    picks.choose = [str(target)]
    root = two_packs.file_tree.topLevelItem(0)
    items = menu_of(two_packs, two_packs.file_tree, branch_point(two_packs, root), monkeypatch)

    press(items, "Export Asset details...")

    assert csv_header(target) == list(COLUMNS)


def test_copied_rows_from_two_packs_carry_the_filename_column(two_packs, qapp):
    """The clipboard decides the column exactly as a saved listing would.

    Two rows from two packs, so the ninth column is the answer to a question
    with more than one answer - and no header row, because a paste goes next to
    the grid, not into a file.
    """
    choose_rows(two_packs, 0, 5)

    asset_item(two_packs, "Copy Asset details").trigger()

    rows = list(csv.reader(io.StringIO(qapp.clipboard().text())))
    assert len(rows) == 2
    assert all(len(row) == len(COLUMNS) for row in rows)
    assert {Path(row[-1]).name for row in rows} == {"5kuids.cdp", "wozek lxd2.cdp"}


def test_copied_rows_from_one_pack_leave_the_filename_column_out(two_packs, qapp):
    """The same two packs open, and three rows out of one of them."""
    choose_rows(two_packs, 0, 1, 2)

    asset_item(two_packs, "Copy Asset details").trigger()

    rows = list(csv.reader(io.StringIO(qapp.clipboard().text())))
    assert len(rows) == 3
    assert all(len(row) == len(GRID_COLUMNS) for row in rows)


def test_the_edit_menu_copy_spans_the_packs_it_copies(two_packs, qapp):
    """The whole listing is more than one pack, so the column goes in."""
    menu_item(two_packs, "Edit", "Copy Asset details").trigger()

    rows = list(csv.reader(io.StringIO(qapp.clipboard().text())))
    assert len(rows) == 6
    assert all(len(row) == len(COLUMNS) for row in rows)


# ---------------------------------------------------------------------------
# extracting
# ---------------------------------------------------------------------------
def wait_for_extraction(win, qapp) -> None:
    """Let the worker finish and its signals arrive."""
    assert win.run_kind == "extracting", "no extraction was started"
    win.worker.wait(10000)
    qapp.processEvents()


def test_extracting_all_writes_one_file_per_asset(five_st, picks, qapp, tmp_path):
    picks.choose = [str(tmp_path)]
    five_st.extract_all()
    wait_for_extraction(five_st, qapp)

    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "kuid 303030 10091.cdp",
        "kuid 303030 10092.cdp",
        "kuid 5699 223000.cdp",
        "kuid 5699 3200131.cdp",
        "kuid 5699 320014.cdp",
    ]
    assert "5 saved" in five_st.lbl_status.text()
    assert five_st.progress.isHidden()


def test_the_files_that_went_out_read_back_as_the_assets_that_went_in(
    five_st, picks, qapp, tmp_path
):
    from cdpexplorer.chump import read_assets

    picks.choose = [str(tmp_path)]
    five_st.extract_all()
    wait_for_extraction(five_st, qapp)

    wanted = {asset.kuid_text for asset in five_st.table.assets}
    written = {asset.kuid_text for path in tmp_path.iterdir() for asset in read_assets(path)}
    assert written == wanted


def test_the_progress_bar_follows_along(five_st, picks, qapp, tmp_path):
    picks.choose = [str(tmp_path)]
    five_st.extract_all()
    assert five_st.progress.maximum() == 5
    wait_for_extraction(five_st, qapp)
    assert five_st.progress.value() == 5


def test_the_name_pattern_the_settings_ask_for_is_the_one_written(
    five_st, picks, qapp, tmp_path
):
    five_st.settings.file_name_pattern = "$username $kuid"
    picks.choose = [str(tmp_path)]
    five_st.extract_all()
    wait_for_extraction(five_st, qapp)

    assert "Al_trava_1 kuid 303030 10091.cdp" in [path.name for path in tmp_path.iterdir()]


def test_the_underscores_the_settings_ask_for_are_the_ones_written(
    five_st, picks, qapp, tmp_path
):
    five_st.settings.use_underscores = True
    picks.choose = [str(tmp_path)]
    five_st.extract_all()
    wait_for_extraction(five_st, qapp)

    assert "kuid_303030_10091.cdp" in [path.name for path in tmp_path.iterdir()]


def test_only_the_selected_rows_are_extracted(five_st, picks, qapp, tmp_path):
    five_st.table.clearSelection()
    choose_rows(five_st, 0, 2)
    picks.choose = [str(tmp_path)]
    five_st._extract_these()
    wait_for_extraction(five_st, qapp)

    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "kuid 303030 10091.cdp",
        "kuid 303030 10092.cdp",
    ]


# ---------------------------------------------------------------------------
# files the chosen folder already holds
# ---------------------------------------------------------------------------
BUTTONS = QMessageBox.StandardButton


class _Answers:
    """What the overwrite box was asked, and which button was pressed."""

    def __init__(self) -> None:
        #: the buttons pressed, in the order the boxes were asked
        self.press: list[BUTTONS] = []
        #: one entry per box: its title, what it said, and the buttons it offered
        self.asked: list[tuple[str, str, int]] = []

    def press_box(self, box) -> BUTTONS:
        self.asked.append((box.windowTitle(), box.text(), box.standardButtons()))
        return self.press.pop(0) if self.press else BUTTONS.No


@pytest.fixture
def overwrite(monkeypatch):
    """The overwrite box answered from ``press`` instead of by a person.

    The box itself is the window's own, so what a test reads back is the real
    question with the real buttons.  With no answer left in the list the box is
    answered No, which is the answer that keeps the file that is there.
    """
    answers = _Answers()

    def press(box):
        return answers.press_box(box)

    monkeypatch.setattr(QMessageBox, "exec", press)
    return answers


def already_there(tmp_path: Path, *names: str, contents: bytes = b"old bytes") -> list[Path]:
    """Files standing in the way, written before the extraction is asked for."""
    made = [tmp_path / name for name in names]
    for path in made:
        path.write_bytes(contents)
    return made


def test_an_empty_folder_is_asked_nothing_about(five_st, picks, qapp, tmp_path, overwrite):
    """The usual case: nothing is there, so nothing is asked.

    This is what keeps the questions out of an ordinary extraction: a person
    who is not replacing anything should not be stopped on the way to a folder.
    """
    picks.choose = [str(tmp_path)]
    five_st.extract_all()
    wait_for_extraction(five_st, qapp)

    assert overwrite.asked == []
    assert len(list(tmp_path.iterdir())) == 5


def test_a_file_that_is_there_is_asked_about_before_anything_is_written(
    five_st, picks, qapp, tmp_path, overwrite
):
    """One box, naming the file, and the file is replaced when the answer is Yes."""
    already_there(tmp_path, "kuid 303030 10091.cdp")
    overwrite.press = [BUTTONS.Yes]
    picks.choose = [str(tmp_path)]

    five_st.extract_all()
    wait_for_extraction(five_st, qapp)

    assert len(overwrite.asked) == 1
    title, text, _ = overwrite.asked[0]
    assert title == "Already exists"
    assert text == "kuid 303030 10091.cdp already exists.\nOverwrite it?"
    assert read_assets(tmp_path / "kuid 303030 10091.cdp")[0].kuid_text == "<kuid:303030:10091>"


def test_answering_no_keeps_the_file_that_is_there(five_st, picks, qapp, tmp_path, overwrite):
    already_there(tmp_path, "kuid 303030 10091.cdp")
    overwrite.press = [BUTTONS.No]
    picks.choose = [str(tmp_path)]

    five_st.extract_all()
    wait_for_extraction(five_st, qapp)

    assert (tmp_path / "kuid 303030 10091.cdp").read_bytes() == b"old bytes"
    assert len(list(tmp_path.iterdir())) == 5, "the other four are still written"
    assert five_st.lbl_status.text().startswith("4 saved, 1 skipped")


def test_one_file_to_replace_offers_only_yes_and_no(five_st, picks, qapp, tmp_path, overwrite):
    """No "to All" buttons when there is exactly one question to answer."""
    already_there(tmp_path, "kuid 303030 10091.cdp")
    overwrite.press = [BUTTONS.Yes]
    picks.choose = [str(tmp_path)]

    five_st.extract_all()
    wait_for_extraction(five_st, qapp)

    assert overwrite.asked[0][2] == BUTTONS.Yes | BUTTONS.No


def test_several_files_to_replace_offer_yes_to_all_and_ask_once(
    five_st, picks, qapp, tmp_path, overwrite
):
    already_there(tmp_path, "kuid 303030 10091.cdp", "kuid 303030 10092.cdp")
    overwrite.press = [BUTTONS.YesAll]
    picks.choose = [str(tmp_path)]

    five_st.extract_all()
    wait_for_extraction(five_st, qapp)

    assert len(overwrite.asked) == 1, "Yes to All settles the second file as well"
    assert overwrite.asked[0][2] == (
        BUTTONS.Yes | BUTTONS.No | BUTTONS.YesAll | BUTTONS.NoAll | BUTTONS.Cancel
    )
    for name in ("kuid 303030 10091.cdp", "kuid 303030 10092.cdp"):
        assert read_assets(tmp_path / name), name


def test_no_to_all_keeps_every_file_that_is_there(five_st, picks, qapp, tmp_path, overwrite):
    already_there(tmp_path, "kuid 303030 10091.cdp", "kuid 303030 10092.cdp")
    overwrite.press = [BUTTONS.NoAll]
    picks.choose = [str(tmp_path)]

    five_st.extract_all()
    wait_for_extraction(five_st, qapp)

    assert len(overwrite.asked) == 1, "No to All settles the second file as well"
    for name in ("kuid 303030 10091.cdp", "kuid 303030 10092.cdp"):
        assert (tmp_path / name).read_bytes() == b"old bytes", name
    assert five_st.lbl_status.text().startswith("3 saved, 2 skipped")


def test_a_plain_answer_settles_one_file_and_the_next_is_asked_again(
    five_st, picks, qapp, tmp_path, overwrite
):
    """Yes and No are about the file in front of the person, not the whole run."""
    already_there(tmp_path, "kuid 303030 10091.cdp", "kuid 303030 10092.cdp")
    overwrite.press = [BUTTONS.Yes, BUTTONS.No]
    picks.choose = [str(tmp_path)]

    five_st.extract_all()
    wait_for_extraction(five_st, qapp)

    assert len(overwrite.asked) == 2
    assert read_assets(tmp_path / "kuid 303030 10091.cdp")
    assert (tmp_path / "kuid 303030 10092.cdp").read_bytes() == b"old bytes"


def test_cancel_stops_the_whole_extraction(five_st, picks, tmp_path, overwrite):
    """Cancel means "not this run", so nothing is written - not even the free ones."""
    already_there(tmp_path, "kuid 303030 10091.cdp")
    overwrite.press = [BUTTONS.Cancel]
    picks.choose = [str(tmp_path)]

    five_st.extract_all()

    assert not five_st.run_kind, "no run was started at all"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["kuid 303030 10091.cdp"]
    assert (tmp_path / "kuid 303030 10091.cdp").read_bytes() == b"old bytes"
    assert five_st.lbl_status.text() == "The extraction stopped."


def test_the_questions_are_answered_before_the_folder_is_written_to(
    five_st, picks, qapp, tmp_path, overwrite
):
    """Every box is closed before the worker starts, so the thread never asks.

    The questions are watched from the moment the extraction is asked for: an
    answer given while a file is being written would be a question too late,
    and a thread that is writing has no business opening a box of its own.
    """
    already_there(tmp_path, "kuid 303030 10091.cdp")
    overwrite.press = [BUTTONS.Yes]
    picks.choose = [str(tmp_path)]

    five_st.extract_all()

    assert len(overwrite.asked) == 1, "asked before the run was started"
    wait_for_extraction(five_st, qapp)
    assert read_assets(tmp_path / "kuid 303030 10091.cdp")


def test_one_asset_extracted_from_the_menu_goes_to_the_file_it_is_named(
    five_st, picks, tmp_path
):
    """One asset asked for by name needs no folder: the name is the destination."""
    five_st.table.clearSelection()
    five_st.table.selectRow(0)
    target = tmp_path / "just this one.cdp"
    picks.choose = [str(target)]
    five_st._extract_these()

    assert [path.name for path in tmp_path.iterdir()] == ["just this one.cdp"]
    assert "Wrote" in five_st.lbl_status.text()


def test_the_extract_dialog_offers_the_two_pack_endings(five_st, picks, tmp_path):
    """A .cdp and a .cdp2 are the same container, so both are on offer.

    A loose .chump is the kind that cannot be written, and it is the one that
    is missing from the list.
    """
    five_st.table.clearSelection()
    five_st.table.selectRow(0)
    picks.choose = [str(tmp_path / "one.cdp")]
    five_st._extract_these()

    entries = picks.asked[0][3].split(";;")
    assert [entry.partition(" (")[0] for entry in entries] == ["CDP files", "CDP2 files"]
    assert entries[0].endswith("(*.cdp)") and entries[1].endswith("(*.cdp2)")


def test_an_extraction_named_as_a_chump_is_still_written_as_a_CDP(
    five_st, picks, tmp_path
):
    five_st.table.clearSelection()
    five_st.table.selectRow(0)
    picks.choose = [str(tmp_path / "kuid 303030 10091.chump")]
    five_st._extract_these()

    assert [path.name for path in tmp_path.iterdir()] == ["kuid 303030 10091.cdp"]


def test_an_extraction_named_as_a_cdp2_is_written_under_that_ending(
    five_st, picks, tmp_path
):
    """The ending asked for is the ending written, whatever the asset came out of.

    The pack on the other side of the write is a pack either way, so the file
    that comes out of a .cdp reads back the same under either name.
    """
    five_st.table.clearSelection()
    five_st.table.selectRow(0)
    picks.choose = [str(tmp_path / "kuid 303030 10091.cdp2")]
    five_st._extract_these()

    written = tmp_path / "kuid 303030 10091.cdp2"
    assert [asset.kuid_text for asset in read_assets(written)] == ["<kuid:303030:10091>"]


def test_a_cdp2_name_already_taken_gets_a_number(five_st, picks, tmp_path):
    """Two asks for one name write two files, both under that ending."""
    five_st.table.clearSelection()
    five_st.table.selectRow(0)
    named = str(tmp_path / "same.cdp2")
    picks.choose = [named, named]
    five_st._extract_these()
    five_st._extract_these()

    assert sorted(path.name for path in tmp_path.iterdir()) == ["same (1).cdp2", "same.cdp2"]


def test_extracting_with_nothing_selected_says_so(window, picks, tmp_path):
    picks.choose = [str(tmp_path)]
    window._extract_these()
    assert not window.run_kind
    assert "No asset is selected" in window.lbl_status.text()


def test_extracting_an_empty_listing_says_there_is_nothing(five_st, picks, tmp_path):
    five_st.close_all()
    picks.choose = [str(tmp_path)]
    five_st.extract_all()
    assert not five_st.run_kind
    assert "nothing to extract" in five_st.lbl_status.text()


def test_a_cancelled_folder_dialog_starts_nothing(five_st, picks, tmp_path):
    picks.choose = [""]
    five_st.extract_all()
    assert not five_st.run_kind
    assert list(tmp_path.iterdir()) == []


def test_an_asset_whose_pack_has_gone_away_is_reported(window, picks, qapp, tmp_path, said):
    """A pack listed a moment ago can be deleted before its assets are written."""
    copy = tmp_path / "copy.cdp"
    copy.write_bytes((SAMPLES / "5kuids.cdp").read_bytes())
    window.open_paths([str(copy)])
    wait_for_open(window)
    copy.unlink()

    out = tmp_path / "out"
    picks.choose = [str(out)]
    window.extract_all()
    wait_for_extraction(window, qapp)

    assert "5 failed" in window.lbl_status.text()
    assert said and said[-1][0] == "warning"
    assert "copy.cdp" in said[-1][2]
    assert not out.exists() or not any(out.iterdir())


# ---------------------------------------------------------------------------
# packing: several assets written out as one CDP file
# ---------------------------------------------------------------------------
def test_packing_a_run_of_rows_writes_one_pack_holding_them(five_st, picks, tmp_path):
    """One file, every picked row inside it, in the order the listing shows them."""
    choose_rows(five_st, 1, 2, 3)
    picks.choose = [str(tmp_path / "three of them.cdp")]

    five_st._pack_these()

    written = tmp_path / "three of them.cdp"
    assert [path.name for path in tmp_path.iterdir()] == ["three of them.cdp"]
    assert [asset.kuid_text for asset in read_assets(written)] == [
        five_st.table.item(row, COL_KUID).text() for row in (1, 2, 3)
    ]
    assert "Wrote" in five_st.lbl_status.text()


def test_the_file_menu_packs_everything_that_is_open(two_packs, picks, tmp_path):
    """Two open packs, one written: what the File menu asks is the whole listing.

    A filter hiding rows does not change the answer, the same as the File menu's
    exports: the two open files are what was opened, and all six assets go in.
    """
    two_packs.filter_bar.filter_field.setText("track")
    picks.choose = [str(tmp_path / "everything.cdp")]

    two_packs.pack_all()

    written = tmp_path / "everything.cdp"
    assert [path.name for path in tmp_path.iterdir()] == ["everything.cdp"]
    assert len(read_assets(written)) == 6


def test_assets_from_two_packs_come_back_in_the_one_pack(two_packs, picks, tmp_path):
    """Which file an asset came out of is nothing to the pack written from it."""
    choose_rows(two_packs, 0, 5)
    picks.choose = [str(tmp_path / "a pair.cdp")]

    two_packs._pack_these()

    assert [asset.kuid_text for asset in read_assets(tmp_path / "a pair.cdp")] == [
        two_packs.table.item(0, COL_KUID).text(),
        two_packs.table.item(5, COL_KUID).text(),
    ]


def test_the_pack_dialog_offers_the_two_pack_endings(five_st, picks, tmp_path):
    """A ``.cdp`` and a ``.cdp2`` are the same container, so both are on offer."""
    choose_rows(five_st, 0, 1)
    picks.choose = [str(tmp_path / "one")]

    five_st._pack_these()

    entries = picks.asked[-1][3].split(";;")
    assert [entry.partition(" (")[0] for entry in entries] == ["CDP files", "CDP2 files"]
    assert entries[0].endswith("(*.cdp)") and entries[1].endswith("(*.cdp2)")


def test_a_pack_answered_with_the_cdp2_kind_is_written_as_one(five_st, picks, tmp_path):
    """The kind the dialog was left on is the ending, when the name says nothing.

    Both names hold the same pack, so the choice is only about what somebody
    sees in a folder - and the kind they picked out of the box is the answer.
    """
    choose_rows(five_st, 0, 1)
    picks.choose = [str(tmp_path / "downloaded")]
    picks.kinds = ["CDP2 files (*.cdp2)"]

    five_st._pack_these()

    written = tmp_path / "downloaded.cdp2"
    assert [path.name for path in tmp_path.iterdir()] == ["downloaded.cdp2"]
    assert len(read_assets(written)) == 2


def test_a_pack_named_as_a_chump_is_written_as_a_pack(five_st, picks, tmp_path):
    """A loose ``.chump`` is the one kind that cannot be written, so the ending is
    taken as part of the name rather than argued about."""
    choose_rows(five_st, 0, 1)
    picks.choose = [str(tmp_path / "loose.chump")]

    five_st._pack_these()

    assert [path.name for path in tmp_path.iterdir()] == ["loose.cdp"]


def test_the_pack_dialog_starts_at_the_file_the_assets_came_out_of(five_st, picks, tmp_path):
    """A run out of one pack is offered that pack's own name, in its own folder."""
    choose_rows(five_st, 0, 1)
    picks.choose = [str(tmp_path / "few.cdp")]

    five_st._pack_these()

    started = Path(picks.asked[-1][2])
    origin = five_st.table.assets[0].source
    assert started.parent == origin.parent
    assert started.name == origin.stem


def test_assets_from_two_files_are_offered_a_name_of_their_own(two_packs, picks, tmp_path):
    """Two open packs have no one name to lend, so the name says what it is."""
    choose_rows(two_packs, 0, 5)
    picks.choose = [str(tmp_path / "mixed.cdp")]

    two_packs._pack_these()

    started = Path(picks.asked[-1][2])
    assert started.name == "New pack"
    assert started.parent == Path(two_packs._last_folder())


def test_one_asset_on_its_own_does_not_offer_packing(five_st, monkeypatch, qapp):
    """One asset in one pack is what "Extract as individual CDP..." already writes.

    The item belongs to the run of rows, and it arrives the moment a second row
    is dragged in beside the first.
    """
    on_screen(five_st, qapp)
    one_row = menu_of(five_st, five_st.table, row_point(five_st, 0), monkeypatch)
    assert list(one_row) == ONE
    assert "Pack to CDP" not in one_row

    choose_rows(five_st, 0, 1)
    assert list(menu_of(five_st, five_st.table, row_point(five_st, 0), monkeypatch)) == MANY


def test_the_root_and_a_file_branch_offer_packing(two_packs, monkeypatch, qapp):
    """The root is every opened asset and a branch is one file's; both are a run.

    A file branch adds its own Remove below a line, which is the one item that
    is not an asset command; the pack item sits where the listing's menu puts it.
    """
    on_screen(two_packs, qapp)
    root = two_packs.file_tree.topLevelItem(0)
    tree = two_packs.file_tree
    pack = branch(two_packs, "5kuids.cdp")

    assert list(menu_of(two_packs, tree, branch_point(two_packs, root), monkeypatch)) == MANY
    assert list(menu_of(two_packs, tree, branch_point(two_packs, pack), monkeypatch)) == MANY + ["Remove"]


def test_a_pack_written_from_a_whole_pack_reads_back_the_same(five_st, picks, tmp_path):
    """A pack written from a pack is a pack, not a shape only this program reads.

    Every asset comes back with the same listing and the same files inside it, so
    an extraction or an unpacking of the new file answers exactly as it did of
    the one the rows were read out of.
    """
    choose_rows(five_st, 0, 1, 2, 3, 4)
    picks.choose = [str(tmp_path / "all five.cdp")]

    five_st._pack_these()

    written = tmp_path / "all five.cdp"
    assert [asset.grid_row() for asset in read_assets(written)] == [
        asset.grid_row() for asset in read_assets(SAMPLES / "5kuids.cdp")
    ]
    assert names_inside(written) == names_inside(SAMPLES / "5kuids.cdp")


def names_inside(path: Path) -> list[list[str]]:
    """The files of every asset of a pack, in the order the pack holds its assets."""
    return [
        sorted(name for name, _bytes in contents.files)
        for contents in asset_contents(path)
    ]


def test_the_same_asset_open_twice_is_refused_by_name(window, picks, tmp_path, said):
    """One kuid twice in one pack is a pack the game cannot read back.

    So the run stops with the name of that kuid, and no file is written that
    nobody could load.
    """
    twin = tmp_path / "again.cdp"
    twin.write_bytes((SAMPLES / "5kuids.cdp").read_bytes())
    window.open_paths([str(SAMPLES / "5kuids.cdp"), str(twin)])
    wait_for_open(window)

    picks.choose = [str(tmp_path / "twice.cdp")]
    window.pack_all()

    assert not (tmp_path / "twice.cdp").exists()
    assert said and said[-1][0] == "warning"
    assert "<kuid:303030:10091>" in said[-1][2]
    assert "Could not write" in window.lbl_status.text()


def test_packing_with_nothing_selected_says_so(window, picks, tmp_path):
    picks.choose = [str(tmp_path / "nothing.cdp")]
    window._pack_these()
    assert "No asset is selected" in window.lbl_status.text()
    assert list(tmp_path.iterdir()) == []


def test_packing_an_empty_listing_says_there_is_nothing(five_st, picks, tmp_path):
    five_st.close_all()
    picks.choose = [str(tmp_path / "nothing.cdp")]
    five_st.pack_all()
    assert "nothing to pack" in five_st.lbl_status.text()
    assert list(tmp_path.iterdir()) == []


def test_a_cancelled_name_writes_no_pack(five_st, picks, tmp_path):
    choose_rows(five_st, 0, 1)
    picks.choose = [""]
    five_st._pack_these()
    assert list(tmp_path.iterdir()) == []


def test_a_pack_whose_file_has_gone_away_is_reported(window, picks, tmp_path, said):
    """The listing can outlive the pack its rows came from."""
    copy = tmp_path / "copy.cdp"
    copy.write_bytes((SAMPLES / "5kuids.cdp").read_bytes())
    window.open_paths([str(copy)])
    wait_for_open(window)
    copy.unlink()

    picks.choose = [str(tmp_path / "gone.cdp")]
    window.pack_all()

    assert not (tmp_path / "gone.cdp").exists()
    assert said and said[-1][0] == "warning"
    assert "copy.cdp" in said[-1][2]


# ---------------------------------------------------------------------------
# unpacking: the files an asset carries, written out as files of their own
# ---------------------------------------------------------------------------
def wait_for_unpacking(win, qapp) -> None:
    """Let the unpacking finish and its signals arrive."""
    assert win.run_kind == "unpacking", "no unpacking was started"
    win.worker.wait(20000)
    qapp.processEvents()


def files_under(where: Path) -> list[str]:
    """Every file a run left under ``where``, as a path from that folder."""
    return sorted(
        str(path.relative_to(where)).replace("\\", "/")
        for path in where.rglob("*")
        if path.is_file()
    )


def one_spelling(text: str) -> str:
    """``text`` with any folder separator written as a slash.

    The overwrite box names a file by its path inside the folder just chosen, and
    that path is spelled with a backslash on Windows and a slash everywhere else.
    Reading the answers through this lets one sentence stand for every system.
    """
    return text.replace("\\", "/")


def child_named(item, name):
    """The branch of the tree showing ``name``, wherever it sits among its brothers.

    The tree lists an asset's files in the order the pack holds them, which is
    nobody's alphabetical order; a test that wants one named file should not have
    to count siblings to say which one it means.
    """
    for index in range(item.childCount()):
        if item.child(index).text(0) == name:
            return item.child(index)
    raise AssertionError(f"nothing called {name!r} under {item.text(0)!r}")


def test_unpacking_all_writes_one_folder_per_asset_with_its_files_inside(
    five_st, picks, qapp, tmp_path
):
    picks.choose = [str(tmp_path)]
    five_st.unpack_all()
    wait_for_unpacking(five_st, qapp)

    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "kuid 303030 10091",
        "kuid 303030 10092",
        "kuid 5699 223000",
        "kuid 5699 3200131",
        "kuid 5699 320014",
    ]
    assert "kuid 303030 10091/1.jpg" in files_under(tmp_path)
    assert "kuid 303030 10091/config.chump" in files_under(tmp_path)
    assert "60 files saved" in five_st.lbl_status.text()
    assert five_st.progress.isHidden()


def test_the_hierarchy_an_asset_holds_comes_out_as_the_same_hierarchy(
    two_packs, picks, qapp, tmp_path
):
    """A folder inside an asset is a folder where it lands, not a name with a slash.

    The packs hold two kinds of pack and six assets between them; what comes out
    is the tree the tree on the left shows, folder per asset and folder inside it.
    """
    picks.choose = [str(tmp_path)]
    two_packs.unpack_all()
    wait_for_unpacking(two_packs, qapp)

    written = files_under(tmp_path)
    assert "kuid 393457 13/lxd2_shadow/black.tga" in written
    assert "kuid 393457 13/hamulec.tga" in written
    assert "kuid 5699 3200131/b/block2.bmp" in written
    assert len(written) == 73, "67 files of the two packs, and one config for each of six assets"


def test_the_progress_bar_of_an_unpacking_counts_files_not_assets(
    five_st, picks, qapp, tmp_path
):
    """Fifty-five files in five assets, plus the five configs, and the bar counts all of them."""
    picks.choose = [str(tmp_path)]
    five_st.unpack_all()
    assert five_st.progress.maximum() == 60
    wait_for_unpacking(five_st, qapp)

    assert five_st.progress.value() == 60
    assert five_st.lbl_status.text().startswith("60 files saved")


def test_the_settings_decide_whether_the_config_comes_out_as_text(
    five_st, picks, qapp, tmp_path
):
    """The tick in the settings box is what names an asset's settings ``config.txt``.

    Off, the asset comes out the way the game keeps it: the tags of
    ``config.chump``.  On, the same settings come out as the text its own editing
    folders hold, and no ``config.chump`` beside it.
    """
    five_st.settings.config_as_text = True
    picks.choose = [str(tmp_path)]
    five_st.unpack_all()
    wait_for_unpacking(five_st, qapp)

    written = files_under(tmp_path)
    assert "kuid 303030 10091/config.txt" in written
    assert not [name for name in written if name.endswith("config.chump")]
    assert (tmp_path / "kuid 303030 10091" / "config.txt").read_bytes().startswith(
        b"\xef\xbb\xbf\r\nkuid "
    )


def test_the_naming_the_settings_ask_for_names_the_asset_folders(
    five_st, picks, qapp, tmp_path
):
    """The same pattern that names an extracted asset names its folder here."""
    five_st.settings.file_name_pattern = "$username"
    picks.choose = [str(tmp_path)]
    five_st.unpack_all()
    wait_for_unpacking(five_st, qapp)

    assert "Al_trava_1/1.jpg" in files_under(tmp_path)
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "0wires 0 pylons cat bridge1",
        "0wires 0 pylons cat bridge2",
        "1w ancor",
        "Al_trava_1",
        "Al_trava_2",
    ]


def test_only_the_selected_rows_are_unpacked(five_st, picks, qapp, tmp_path):
    five_st.table.clearSelection()
    choose_rows(five_st, 0, 2)
    picks.choose = [str(tmp_path)]
    five_st._unpack_these()
    wait_for_unpacking(five_st, qapp)

    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "kuid 303030 10091",
        "kuid 303030 10092",
    ]


def test_an_Asset_menu_unpacking_works_on_the_rows_selected(five_st, picks, qapp, tmp_path):
    """The menu bar asks about the listing the way a right click does."""
    on_screen(five_st, qapp)
    choose_rows(five_st, 1)
    picks.choose = [str(tmp_path)]

    asset_item(five_st, "Unpack files to...").trigger()
    wait_for_unpacking(five_st, qapp)

    assert [path.name for path in tmp_path.iterdir()] == ["kuid 5699 3200131"]


def test_the_File_menu_item_is_the_shortcut_answer(five_st, picks, qapp, tmp_path):
    """Ctrl+U, spelled out: the whole listing, whatever the listing has selected."""
    on_screen(five_st, qapp)
    choose_rows(five_st, 0)
    picks.choose = [str(tmp_path)]

    menu_item(five_st, "File", "Unpack all files to...").trigger()
    wait_for_unpacking(five_st, qapp)

    assert len(list(tmp_path.iterdir())) == 5


def test_an_unpacking_of_an_empty_listing_says_there_is_nothing(five_st, picks, tmp_path):
    five_st.close_all()
    picks.choose = [str(tmp_path)]
    five_st.unpack_all()

    assert not five_st.run_kind
    assert "nothing to unpack" in five_st.lbl_status.text()


def test_a_cancelled_folder_dialog_starts_no_unpacking(five_st, picks, tmp_path):
    picks.choose = [""]
    five_st.unpack_all()

    assert not five_st.run_kind
    assert list(tmp_path.iterdir()) == []


def test_a_file_of_an_asset_unpacked_by_name_goes_where_it_is_named(
    two_packs, picks, monkeypatch, qapp, tmp_path
):
    """One texture asked for by itself: a name, not a folder of folders."""
    on_screen(two_packs, qapp)
    texture = child_named(
        child_named(branch(two_packs, "wozek lxd2.cdp").child(0), "lxd2_shadow"),
        "black.texture.txt",
    )
    target = tmp_path / "the shadow description.txt"
    picks.choose = [str(target)]

    items = menu_of(two_packs, two_packs.file_tree, branch_point(two_packs, texture), monkeypatch)
    press(items, "Unpack to...")

    assert target.read_bytes() == b"Primary=black.tga\r\nTile=st\r\n"
    assert [path.name for path in tmp_path.iterdir()] == ["the shadow description.txt"]
    assert "Wrote" in two_packs.lbl_status.text()


def test_the_name_one_file_is_offered_starts_at_the_file_that_was_clicked(
    two_packs, picks, monkeypatch, qapp, tmp_path
):
    """The dialog opens where the pack is, with the clicked name in front."""
    on_screen(two_packs, qapp)
    texture = child_named(
        child_named(branch(two_packs, "wozek lxd2.cdp").child(0), "lxd2_shadow"),
        "black.texture.txt",
    )
    picks.choose = [str(tmp_path / "kept.txt")]

    items = menu_of(two_packs, two_packs.file_tree, branch_point(two_packs, texture), monkeypatch)
    press(items, "Unpack to...")

    kind, title, start, kinds = picks.asked[0]
    assert (kind, title) == ("save", "Unpack file")
    assert Path(start).name == "black.texture.txt"
    assert Path(start).parent == SAMPLES
    assert kinds == "All files (*)"


def test_a_name_typed_over_an_existing_file_is_asked_about_and_can_be_kept(
    two_packs, picks, monkeypatch, qapp, tmp_path, overwrite
):
    """The name was typed rather than chosen, so "No" keeps it and writes nothing."""
    on_screen(two_packs, qapp)
    texture = child_named(
        child_named(branch(two_packs, "wozek lxd2.cdp").child(0), "lxd2_shadow"),
        "black.texture.txt",
    )
    taken = tmp_path / "kept.txt"
    taken.write_bytes(b"mine")
    overwrite.press = [BUTTONS.No]
    picks.choose = [str(taken)]

    items = menu_of(two_packs, two_packs.file_tree, branch_point(two_packs, texture), monkeypatch)
    press(items, "Unpack to...")

    assert taken.read_bytes() == b"mine"
    assert "Left" in two_packs.lbl_status.text()


def test_a_folder_of_an_asset_unpacks_only_the_files_it_holds(
    two_packs, picks, monkeypatch, qapp, tmp_path
):
    """The clicked folder lands in the chosen folder, with nothing above it.

    There is no folder named for the asset in the way, because the asset was not
    what was picked out: its folder was, and that comes across as it stands.
    """
    on_screen(two_packs, qapp)
    folder = child_named(branch(two_packs, "wozek lxd2.cdp").child(0), "lxd2_shadow")
    picks.choose = [str(tmp_path)]

    items = menu_of(two_packs, two_packs.file_tree, branch_point(two_packs, folder), monkeypatch)
    press(items, "Unpack to...")
    wait_for_unpacking(two_packs, qapp)

    assert [path.name for path in tmp_path.iterdir()] == ["lxd2_shadow"]
    assert files_under(tmp_path) == [
        "lxd2_shadow/black.texture.txt",
        "lxd2_shadow/black.tga",
        "lxd2_shadow/lxd2_shadow.im",
    ]


def test_an_asset_branch_unpacks_every_file_it_carries(two_packs, picks, monkeypatch, qapp, tmp_path):
    on_screen(two_packs, qapp)
    asset = branch(two_packs, "wozek lxd2.cdp").child(0)
    assert asset.text(0) == "<kuid:393457:13>"
    picks.choose = [str(tmp_path)]

    items = menu_of(two_packs, two_packs.file_tree, branch_point(two_packs, asset), monkeypatch)
    press(items, "Unpack files to...")
    wait_for_unpacking(two_packs, qapp)

    assert [path.name for path in tmp_path.iterdir()] == ["kuid 393457 13"]
    assert len(files_under(tmp_path)) == 13, "twelve files and the asset's config"


def test_a_pack_branch_unpacks_every_file_of_every_asset_it_holds(
    two_packs, picks, monkeypatch, qapp, tmp_path
):
    """A pack of one asset is still asked about as a pack: a folder, and its own folder."""
    on_screen(two_packs, qapp)
    pack = branch(two_packs, "wozek lxd2.cdp")
    picks.choose = [str(tmp_path)]

    items = menu_of(two_packs, two_packs.file_tree, branch_point(two_packs, pack), monkeypatch)
    press(items, "Unpack files to...")
    wait_for_unpacking(two_packs, qapp)

    assert len(files_under(tmp_path)) == 13
    assert [path.name for path in tmp_path.iterdir()] == ["kuid 393457 13"]


# ---------------------------------------------------------------------------
# an unpacking into a folder that already holds some of them
# ---------------------------------------------------------------------------
def test_an_unpacking_asks_about_a_file_that_is_already_there(
    five_st, picks, qapp, tmp_path, overwrite
):
    taken = tmp_path / "kuid 303030 10091" / "1.jpg"
    taken.parent.mkdir(parents=True)
    taken.write_bytes(b"old bytes")
    overwrite.press = [BUTTONS.Yes]
    picks.choose = [str(tmp_path)]

    five_st.unpack_all()
    wait_for_unpacking(five_st, qapp)

    assert len(overwrite.asked) == 1
    assert overwrite.asked[0][0] == "Already exists"
    assert one_spelling(overwrite.asked[0][1]) == (
        "kuid 303030 10091/1.jpg already exists.\nOverwrite it?"
    )
    assert len(taken.read_bytes()) == 37694


def test_answering_no_to_an_unpacking_keeps_the_file_that_is_there(
    five_st, picks, qapp, tmp_path, overwrite
):
    taken = tmp_path / "kuid 303030 10091" / "1.jpg"
    taken.parent.mkdir(parents=True)
    taken.write_bytes(b"old bytes")
    overwrite.press = [BUTTONS.No]
    picks.choose = [str(tmp_path)]

    five_st.unpack_all()
    wait_for_unpacking(five_st, qapp)

    assert taken.read_bytes() == b"old bytes"
    assert five_st.lbl_status.text().startswith("59 files saved, 1 skipped")


def test_two_files_of_the_same_name_in_two_folders_are_asked_apart(
    five_st, picks, qapp, tmp_path, overwrite
):
    """One asset holds ``block2.bmp`` twice, in a folder and outside it.

    Two boxes that both said "block2.bmp" would be two questions nobody could
    tell apart, so each says where in the chosen folder the file is standing.
    """
    loose = tmp_path / "kuid 5699 3200131" / "block2.bmp"
    nested = tmp_path / "kuid 5699 3200131" / "b" / "block2.bmp"
    for path in (loose, nested):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"old bytes")
    overwrite.press = [BUTTONS.Yes, BUTTONS.No]
    picks.choose = [str(tmp_path)]

    five_st.unpack_all()
    wait_for_unpacking(five_st, qapp)

    asked = sorted(one_spelling(text) for _, text, _ in overwrite.asked)
    assert asked == sorted(
        [
            "kuid 5699 3200131/block2.bmp already exists.\nOverwrite it?",
            "kuid 5699 3200131/b/block2.bmp already exists.\nOverwrite it?",
        ]
    )
    replaced = [path for path in (loose, nested) if path.read_bytes() != b"old bytes"]
    assert len(replaced) == 1, "the one answered Yes, the other left as it was"


def test_yes_to_all_settles_every_file_of_an_unpacking(five_st, picks, qapp, tmp_path, overwrite):
    standing = [
        tmp_path / "kuid 303030 10091" / "1.im",
        tmp_path / "kuid 303030 10092" / "2.im",
    ]
    for path in standing:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"old bytes")
    overwrite.press = [BUTTONS.YesAll]
    picks.choose = [str(tmp_path)]

    five_st.unpack_all()
    wait_for_unpacking(five_st, qapp)

    assert len(overwrite.asked) == 1, "Yes to All settles the second file as well"
    assert five_st.lbl_status.text().startswith("60 files saved")


def test_cancel_at_an_unpacking_question_stops_the_whole_run(five_st, picks, tmp_path, overwrite):
    """Nothing is written, not even the files whose names were free."""
    taken = tmp_path / "kuid 303030 10091" / "1.jpg"
    taken.parent.mkdir(parents=True)
    taken.write_bytes(b"old bytes")
    overwrite.press = [BUTTONS.Cancel]
    picks.choose = [str(tmp_path)]

    five_st.unpack_all()

    assert not five_st.run_kind
    assert files_under(tmp_path) == ["kuid 303030 10091/1.jpg"]
    assert taken.read_bytes() == b"old bytes"
    assert five_st.lbl_status.text() == "The unpacking stopped."


def test_an_unpacking_of_a_pack_that_has_gone_away_is_reported(
    window, picks, qapp, tmp_path, said
):
    """A pack listed a moment ago can be deleted before its files are taken out."""
    copy = tmp_path / "copy.cdp"
    copy.write_bytes((SAMPLES / "5kuids.cdp").read_bytes())
    window.open_paths([str(copy)])
    wait_for_open(window)
    copy.unlink()

    out = tmp_path / "out"
    picks.choose = [str(out)]
    window.unpack_all()
    wait_for_unpacking(window, qapp)

    assert "5 failed" in window.lbl_status.text()
    assert said and said[-1][0] == "warning"
    assert "copy.cdp" in said[-1][2]
    assert not out.exists() or not files_under(out)


# ---------------------------------------------------------------------------
# the bar in the status line, and stopping a run
# ---------------------------------------------------------------------------
class _Slow:
    """A reader, a packer and an unpacker that wait for the test before going on.

    A run that is through in a millisecond cannot be stopped, and a bar that is
    gone before it can be looked at cannot be read.  These hold a run at a file,
    so the test can see the bar, press Cancel, and see what is left after.
    """

    def __init__(self) -> None:
        #: the files the run reached, in the order it reached them
        self.reached: list[str] = []
        self._allow = threading.Semaphore(0)

    def let_go(self, how_many: int = 99) -> None:
        """Let ``how_many`` files through; enough by default to finish a run."""
        for _ in range(how_many):
            self._allow.release()

    def wait_until_reached(self, qapp, how_many: int = 1, seconds: float = 5.0) -> None:
        """Sit in the event loop until the run has reached ``how_many`` files.

        The wait is bounded: a test that asks for a file the run was never going
        to reach should say so, rather than sit there until the whole run of
        tests is killed for it.
        """
        deadline = time.monotonic() + seconds
        while len(self.reached) < how_many:
            qapp.processEvents()
            if time.monotonic() > deadline:
                raise AssertionError(
                    f"the run never reached as many files as {how_many}: {self.reached}"
                )

    def slow_read(self, path):
        """One pack, read only when the test says so."""
        self.reached.append(str(path))
        self._allow.acquire()
        return read_assets(path)

    def slow_pack(self, source, assets):
        """One pack's assets, packed only when the test says so."""
        self.reached.append(str(source))
        self._allow.acquire()
        return extract_assets(source, assets)

    def slow_contents(self, source, assets):
        """One pack's files, taken out only when the test says so."""
        self.reached.append(str(source))
        self._allow.acquire()
        return asset_contents(source, assets)


@pytest.fixture
def slow(monkeypatch):
    """All three runs held at each file: reading a pack, packing one, unpacking one."""
    gates = _Slow()
    monkeypatch.setattr(reader_module, "read_assets", gates.slow_read)
    monkeypatch.setattr(extraction_module, "extract_assets", gates.slow_pack)
    monkeypatch.setattr(unpacking_module, "asset_contents", gates.slow_contents)
    yield gates
    gates.let_go()  # a run still held at a file would outlive its window


def wait_for_bar(qapp, win, value: int, seconds: float = 5.0) -> None:
    """Let the event loop run until the bar in the status line reads ``value``.

    What the run sent and what the window has taken in are two different moments:
    a file is counted by the thread the moment it is read, and by the bar once the
    signal has crossed over.  This waits for the crossing, and says so when it
    never happens.
    """
    deadline = time.monotonic() + seconds
    while win.progress.value() != value:
        qapp.processEvents()
        if time.monotonic() > deadline:
            raise AssertionError(f"the bar never reached {value}: {win.progress.value()}")


def test_reading_files_shows_the_bar_and_a_button_to_stop_it(window, slow, qapp):
    """The window keeps drawing, and says how far the reading has got."""
    paths = [str(SAMPLES / "5kuids.cdp"), str(SAMPLES / "wozek lxd2.cdp")]
    window.open_paths(paths)
    slow.wait_until_reached(qapp)
    slow.let_go()  # the first pack is read, and the second one starts
    slow.wait_until_reached(qapp, 2)  # ... which the test now holds up its sleeve
    wait_for_bar(qapp, window, 1)

    assert window.run_kind == "reading"
    assert window.progress.maximum() == 2, "the bar counts the files it works through"
    assert not window.progress.isHidden()
    assert not window.btn_cancel.isHidden()
    assert window.table.rowCount() == 5, "the first pack is on screen while the next is read"

    slow.let_go()
    wait_for_open(window)
    assert window.table.rowCount() == 6
    assert window.progress.isHidden() and window.btn_cancel.isHidden()
    assert window.run_kind == ""
    assert window.lbl_status.text() == "6 assets from 2 files."


def test_the_cancel_button_stands_beside_the_bar(window, slow, qapp):
    """Where the hand goes after the eye: the stop is next to the bar."""
    assert window.btn_cancel.isHidden(), "nothing on show while nothing is going"

    window.resize(900, 520)
    window.show()
    window.open_paths([str(SAMPLES / "5kuids.cdp")])
    slow.wait_until_reached(qapp)
    qapp.processEvents()

    assert not window.btn_cancel.isHidden()
    assert window.btn_cancel.text() == "Cancel"
    assert window.btn_cancel.x() > window.progress.x(), "the stop stands to the right of the bar"


def test_cancel_stops_reading_and_keeps_what_was_read(window, slow, qapp):
    """The files already on the listing stay; the ones behind are not started."""
    paths = [
        str(SAMPLES / "5kuids.cdp"),
        str(SAMPLES / "wozek lxd2.cdp"),
        str(SAMPLES / "sig_shunt.cdp2"),
    ]
    window.open_paths(paths)
    slow.wait_until_reached(qapp)

    window.btn_cancel.click()
    assert window.lbl_status.text() == "Stopping after the file being worked on..."
    assert not window.btn_cancel.isEnabled(), "the button is spent, and looks it"

    slow.let_go()
    wait_for_open(window)

    assert slow.reached == [paths[0]], "the two behind it were never started"
    assert window.table.rowCount() == 5, "the pack already read is left on the listing"
    assert window.lbl_status.text() == "Stopped: 1 of 3 files read."
    assert window.progress.isHidden() and window.btn_cancel.isHidden()
    assert window.run_kind == ""


def test_cancel_stops_an_extraction_before_the_rest_are_written(
    five_st, slow, picks, qapp, tmp_path
):
    """The same button stops the other kind of run, on the same terms."""
    picks.choose = [str(tmp_path)]
    five_st.extract_all()
    slow.wait_until_reached(qapp)

    five_st.btn_cancel.click()
    slow.let_go()
    wait_for_extraction(five_st, qapp)

    assert list(tmp_path.iterdir()) == [], "the stop was heard before a file was written"
    assert five_st.lbl_status.text().startswith("Stopped:")
    assert "0 saved" in five_st.lbl_status.text()
    assert five_st.progress.isHidden() and five_st.btn_cancel.isHidden()
    assert five_st.run_kind == ""


def test_cancel_stops_an_unpacking_before_the_rest_are_written(
    five_st, slow, picks, qapp, tmp_path
):
    """The unpacking answers to the same button, on the same terms."""
    picks.choose = [str(tmp_path)]
    five_st.unpack_all()
    slow.wait_until_reached(qapp)

    five_st.btn_cancel.click()
    slow.let_go()
    wait_for_unpacking(five_st, qapp)

    assert list(tmp_path.iterdir()) == [], "the stop was heard before a file was written"
    assert five_st.lbl_status.text().startswith("Stopped:")
    assert "0 files saved" in five_st.lbl_status.text()
    assert five_st.progress.isHidden() and five_st.btn_cancel.isHidden()
    assert five_st.run_kind == ""


def test_an_unpacking_is_turned_away_while_a_run_is_going(five_st, slow, picks, qapp, tmp_path):
    """The unpacking is the third job the one bar and one button can stand for."""
    five_st.open_paths([str(SAMPLES / "wozek lxd2.cdp")])
    slow.wait_until_reached(qapp)

    picks.choose = [str(tmp_path)]
    five_st.unpack_all()

    assert five_st.run_kind == "reading", "the unpacking did not start"
    assert "Reading the files is still going" in five_st.lbl_status.text()
    assert list(tmp_path.iterdir()) == []

    slow.let_go()
    wait_for_open(five_st)


def test_a_second_run_is_turned_away_while_one_is_going(five_st, slow, picks, qapp, tmp_path):
    """One bar, one Cancel button: they can only stand for one run at a time."""
    five_st.open_paths([str(SAMPLES / "wozek lxd2.cdp")])
    slow.wait_until_reached(qapp)

    picks.choose = [str(tmp_path)]
    five_st.extract_all()

    assert five_st.run_kind == "reading", "the extraction did not start"
    assert "Reading the files is still going" in five_st.lbl_status.text()
    assert slow.reached == [str(SAMPLES / "wozek lxd2.cdp")], "no packing was asked for"

    slow.let_go()
    wait_for_open(five_st)
    assert list(tmp_path.iterdir()) == []


def test_files_dropped_while_an_extraction_runs_are_refused(five_st, slow, picks, qapp, tmp_path):
    """The other way round: reading waits its turn behind a run that writes."""
    picks.choose = [str(tmp_path)]
    five_st.extract_all()
    slow.wait_until_reached(qapp)

    five_st.open_paths([str(SAMPLES / "wozek lxd2.cdp")])

    assert five_st.run_kind == "extracting", "the reading did not start"
    assert "Extracting is still going" in five_st.lbl_status.text()
    assert five_st.table.rowCount() == 5, "nothing was read behind the extraction's back"

    slow.let_go()
    wait_for_extraction(five_st, qapp)


# ---------------------------------------------------------------------------
# the menu that follows a right click
# ---------------------------------------------------------------------------
def on_screen(window, qapp):
    """The window laid out, so a click has a row or a branch to land on."""
    window.show()
    qapp.processEvents()
    return window


def row_point(window, row: int):
    """Where a right click would land on one row of the listing."""
    return window.table.visualRect(window.table.model().index(row, 0)).center()


def branch_point(window, item):
    """Where a right click would land on one branch of the tree.

    The branches above it are opened on the way: a branch nobody has unfolded
    has no place on the screen for a cursor to be, and a click there would ask
    about whatever happens to be in front of it.
    """
    parent = item.parent()
    while parent is not None:
        parent.setExpanded(True)
        parent = parent.parent()
    QApplication.processEvents()
    return window.file_tree.visualItemRect(item).center()


def choose_rows(window, *rows: int) -> None:
    """Select a run of rows, the way a drag across them does."""
    selection = QItemSelection()
    for row in rows:
        selection.select(window.table.model().index(row, 0), window.table.model().index(row, 0))
    window.table.selectionModel().select(
        selection,
        QItemSelectionModel.SelectionFlag.Rows | QItemSelectionModel.SelectionFlag.Select,
    )


class ContextMenu(dict):
    """What a right click offered, by name, and what the click asked about.

    The second half is kept here because the window only holds on to it while
    its menu is open, and a test presses an item after that menu has been
    answered and gone.
    """

    def __init__(self, window, menu: QMenu, assets, as_group: bool, unpack=None):
        super().__init__(
            (action.text().replace("&", ""), action)
            for action in menu.actions()
            if not action.isSeparator()
        )
        self.window = window
        self.assets = assets
        #: whether the click asked about them as a pack, which is what a file
        #: branch says whatever the pack holds, and an extraction answers to
        self.as_group = as_group
        #: and what an unpacking would take out of them, when the click stood on
        #: one file or folder of one asset rather than on an asset itself
        self.unpack = unpack
        #: every item in the order the menu shows it, separators included, for a
        #: test that cares where an item sits and not only what it is called
        self.order = list(menu.actions())


def menu_of(window, widget, point, monkeypatch) -> ContextMenu:
    """What a right click brings up: one name for each item it offers.

    ``exec`` is answered here rather than showing the menu and waiting for a
    person, which no test can sit through; the test then presses what it wants
    with ``press``.  The "&" of a keyboard mnemonic is dropped from the names,
    which are shared with the Asset menu.
    """
    shown: list = []

    def answer(menu, _at):
        # the click's own answer is only there while its menu is open, so it
        # is taken here, inside the menu's own lifetime
        shown.append(
            (menu, window._clicked_assets, window._clicked_as_group, window._clicked_unpack)
        )

    monkeypatch.setattr(QMenu, "exec", answer)
    if widget is window.file_tree:
        window._tree_menu(point)
    else:
        window._table_menu(point)
    assert len(shown) == 1, "the click was expected to bring up one menu"
    menu, assets, as_group, unpack = shown[0]
    return ContextMenu(window, menu, assets, as_group, unpack)


def no_menu_at(window, widget, point, monkeypatch) -> None:
    """Says that a right click at ``point`` brings up nothing at all."""
    shown: list[QMenu] = []
    monkeypatch.setattr(QMenu, "exec", lambda menu, _at: shown.append(menu))
    if widget is window.file_tree:
        window._tree_menu(point)
    else:
        window._table_menu(point)
    assert shown == []


def press(items: ContextMenu, label: str) -> None:
    """Choose one item of a right-click menu, with that menu still open.

    The item's command works on what the click asked about only while the menu
    is on screen, which is what putting the answer back for the length of the
    press says: both the assets and whether the click stood for a pack, and which
    part of which asset an unpacking would take.
    """
    items.window._clicked_assets = items.assets
    items.window._clicked_as_group = items.as_group
    items.window._clicked_unpack = items.unpack
    try:
        items[label].trigger()
    finally:
        items.window._clicked_assets = None
        items.window._clicked_as_group = False
        items.window._clicked_unpack = None


def window_menu(window, title: str) -> QMenu:
    """One of the window's menus, by the name a person reads."""
    return next(
        action.menu()
        for action in window.menuBar().actions()
        if action.text().replace("&", "") == title
    )


def menu_entries(window, title: str) -> list[str]:
    """A menu's items in the order they hang, a separator written as ``---``."""
    return written_order(window_menu(window, title).actions())


def written_order(actions) -> list[str]:
    """Menu items in the order they hang, a separator written as ``---``."""
    return [
        "---" if action.isSeparator() else action.text().replace("&", "")
        for action in actions
    ]


def menu_shortcuts(window, title: str) -> dict:
    """A menu's items and the shortcut printed beside each, empty for none."""
    return {
        action.text().replace("&", ""): action.shortcut().toString()
        for action in window_menu(window, title).actions()
        if not action.isSeparator()
    }


def asset_menu(window) -> list:
    """The Assets menu's items, without the half the listing does not ask for.

    The menu calls itself "Asset" over one row and "Assets" over a run, which
    is what it is being tested for as often as it is being read.
    """
    return [
        action
        for action in window_menu(window, asset_menu_title(window)).actions()
        if not action.isSeparator() and action.isVisible()
    ]


def asset_menu_title(window) -> str:
    """What the Assets menu calls itself right now: "Asset" or "Assets"."""
    return next(
        action.text().replace("&", "")
        for action in window.menuBar().actions()
        if action.text().replace("&", "") in ("Asset", "Assets")
    )


def labels(actions) -> list[str]:
    """The words of menu items, mnemonics dropped."""
    return [action.text().replace("&", "") for action in actions]


ONE = [
    "Copy KUID",
    "Copy Asset",
    "Copy Asset details",
    "Extract as individual CDP...",
    "Unpack files to...",
]
MANY = [
    "Copy KUID list",
    "Copy Asset list",
    "Copy Asset details",
    "Export KUID list...",
    "Export Asset list...",
    "Export Asset details...",
    "Extract as individual CDPs...",
    "Pack to CDP...",
    "Unpack files to...",
]
#: a folder or a file inside an asset is part of an asset rather than an asset of
#: its own, so its menu holds the one thing there is to ask of it - and says "to"
#: rather than "files to", because what was clicked on is already a file or a folder
WITHIN = ["Unpack to..."]


def test_one_row_offers_that_asset_s_items(five_st, monkeypatch, qapp):
    on_screen(five_st, qapp)
    items = menu_of(five_st, five_st.table, row_point(five_st, 0), monkeypatch)
    assert list(items) == ONE


def test_several_rows_offer_the_listing_s_items(two_packs, monkeypatch, qapp):
    on_screen(two_packs, qapp)
    choose_rows(two_packs, 0, 1, 2)
    items = menu_of(two_packs, two_packs.table, row_point(two_packs, 1), monkeypatch)
    assert list(items) == MANY


def test_a_right_click_leaves_a_run_of_selected_rows_selected(two_packs, monkeypatch, qapp):
    """The drag that made the list is not undone by the click that asked."""
    on_screen(two_packs, qapp)
    choose_rows(two_packs, 0, 1, 2)
    menu_of(two_packs, two_packs.table, row_point(two_packs, 1), monkeypatch)
    assert [index.row() for index in two_packs.table.selectionModel().selectedRows()] == [0, 1, 2]


def test_a_right_click_below_the_rows_brings_nothing_up(five_st, monkeypatch, qapp):
    on_screen(five_st, qapp)
    below = QPoint(five_st.table.viewport().width() - 2, five_st.table.viewport().height() - 2)
    no_menu_at(five_st, five_st.table, below, monkeypatch)


def test_the_menu_of_one_row_copies_that_kuid(five_st, monkeypatch, qapp):
    on_screen(five_st, qapp)
    items = menu_of(five_st, five_st.table, row_point(five_st, 0), monkeypatch)
    press(items, "Copy KUID")
    assert qapp.clipboard().text() == "<kuid:303030:10091>"


def test_the_menu_of_one_row_copies_kuid_and_name(five_st, monkeypatch, qapp):
    on_screen(five_st, qapp)
    items = menu_of(five_st, five_st.table, row_point(five_st, 0), monkeypatch)
    press(items, "Copy Asset")
    assert qapp.clipboard().text() == "<kuid:303030:10091> Al_trava_1"


def test_the_menu_of_one_row_copies_the_row_as_csv(five_st, monkeypatch, qapp):
    on_screen(five_st, qapp)
    items = menu_of(five_st, five_st.table, row_point(five_st, 0), monkeypatch)
    press(items, "Copy Asset details")

    copied = qapp.clipboard().text()
    assert copied.split(",")[0] == "<kuid:303030:10091>"
    assert len(copied.split(",")) == len(GRID_COLUMNS)
    assert not copied.endswith("\n"), "one row, so one line and no more"


def test_the_menu_of_several_rows_copies_their_kuids(two_packs, monkeypatch, qapp):
    on_screen(two_packs, qapp)
    choose_rows(two_packs, 2, 3)
    items = menu_of(two_packs, two_packs.table, row_point(two_packs, 3), monkeypatch)
    press(items, "Copy KUID list")

    assert qapp.clipboard().text() == "<kuid:303030:10092>,<kuid:5699:320014>"


def test_the_menu_of_several_rows_copies_one_line_each(two_packs, monkeypatch, qapp):
    on_screen(two_packs, qapp)
    choose_rows(two_packs, 0, 1)
    items = menu_of(two_packs, two_packs.table, row_point(two_packs, 0), monkeypatch)
    press(items, "Copy Asset list")

    copied = qapp.clipboard().text()
    assert copied.splitlines() == [
        "<kuid:303030:10091> Al_trava_1",
        "<kuid:5699:3200131> 0wires 0 pylons cat bridge1",
    ]
    assert copied.endswith(os.linesep), "the lines are ended the way this system writes them"


def test_the_menu_of_several_rows_copies_every_row_as_csv(two_packs, monkeypatch, qapp):
    on_screen(two_packs, qapp)
    choose_rows(two_packs, 0, 1, 2)
    items = menu_of(two_packs, two_packs.table, row_point(two_packs, 1), monkeypatch)
    press(items, "Copy Asset details")

    lines = qapp.clipboard().text().splitlines()
    assert len(lines) == 3
    assert [line.split(",")[0] for line in lines] == [
        "<kuid:303030:10091>",
        "<kuid:5699:3200131>",
        "<kuid:303030:10092>",
    ]


def test_the_menu_saves_a_kuid_list_to_a_txt_file(five_st, monkeypatch, picks, tmp_path, qapp):
    on_screen(five_st, qapp)
    choose_rows(five_st, 0, 1)
    target = tmp_path / "kuids.txt"
    picks.choose = [str(target)]
    items = menu_of(five_st, five_st.table, row_point(five_st, 0), monkeypatch)
    press(items, "Export KUID list...")

    assert target.read_text(encoding="utf-8") == "<kuid:303030:10091>,<kuid:5699:3200131>"
    assert "Wrote" in five_st.lbl_status.text()


def test_the_menu_saves_an_asset_list_to_a_txt_file(five_st, monkeypatch, picks, tmp_path, qapp):
    on_screen(five_st, qapp)
    choose_rows(five_st, 0, 1)
    target = tmp_path / "assets.txt"
    picks.choose = [str(target)]
    items = menu_of(five_st, five_st.table, row_point(five_st, 0), monkeypatch)
    press(items, "Export Asset list...")

    assert target.read_text(encoding="utf-8").splitlines() == [
        "<kuid:303030:10091> Al_trava_1",
        "<kuid:5699:3200131> 0wires 0 pylons cat bridge1",
    ]


def test_the_menu_saves_the_details_with_a_header(five_st, monkeypatch, picks, tmp_path, qapp):
    on_screen(five_st, qapp)
    choose_rows(five_st, 0, 1)
    target = tmp_path / "details.csv"
    picks.choose = [str(target)]
    items = menu_of(five_st, five_st.table, row_point(five_st, 0), monkeypatch)
    press(items, "Export Asset details...")

    lines = target.read_text(encoding="utf-8").splitlines()
    assert lines[0] == ",".join(GRID_COLUMNS)
    assert len(lines) == 3


def test_the_menu_of_one_asset_extracts_it_to_a_file_it_is_named(five_st, monkeypatch, picks, tmp_path, qapp):
    on_screen(five_st, qapp)
    target = tmp_path / "the first one.cdp"
    picks.choose = [str(target)]
    items = menu_of(five_st, five_st.table, row_point(five_st, 0), monkeypatch)
    press(items, "Extract as individual CDP...")

    assert [path.name for path in tmp_path.iterdir()] == ["the first one.cdp"]
    assert "Wrote" in five_st.lbl_status.text()


def test_the_menu_of_several_assets_extracts_each_to_the_folder_chosen(
    two_packs, monkeypatch, picks, tmp_path, qapp
):
    on_screen(two_packs, qapp)
    choose_rows(two_packs, 0, 1)
    picks.choose = [str(tmp_path)]
    items = menu_of(two_packs, two_packs.table, row_point(two_packs, 0), monkeypatch)
    press(items, "Extract as individual CDPs...")

    wait_for_extraction(two_packs, qapp)
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "kuid 303030 10091.cdp",
        "kuid 5699 3200131.cdp",
    ]


def test_a_file_branch_offers_the_listing_s_items(two_packs, monkeypatch, qapp):
    on_screen(two_packs, qapp)
    items = menu_of(two_packs, two_packs.file_tree, branch_point(two_packs, branch(two_packs, "5kuids.cdp")), monkeypatch)
    # the listing's items, plus the one item only a file's own branch has
    assert list(items) == MANY + ["Remove"]


def test_a_file_branch_works_on_that_file_s_assets_only(
    two_packs, monkeypatch, qapp
):
    on_screen(two_packs, qapp)
    items = menu_of(two_packs, two_packs.file_tree, branch_point(two_packs, branch(two_packs, "5kuids.cdp")), monkeypatch)
    press(items, "Copy KUID list")

    assert qapp.clipboard().text().count(",") == 4
    assert "393457" not in qapp.clipboard().text()


def test_a_file_branch_offers_the_listing_s_items_whatever_it_holds(
    two_packs, monkeypatch, qapp
):
    """A pack holding one asset is asked about the way every pack is.

    The exports and the extract-to-a-folder are what a file branch is for; what
    the pack happens to hold is a different question, and the listing's own
    rule - one row picked out, or a run of them - is left alone.
    """
    on_screen(two_packs, qapp)
    one_asset = branch(two_packs, "wozek lxd2.cdp")
    items = menu_of(two_packs, two_packs.file_tree, branch_point(two_packs, one_asset), monkeypatch)

    assert list(items) == MANY + ["Remove"]
    assert items.as_group

    press(items, "Copy KUID list")
    assert qapp.clipboard().text() == "<kuid:393457:13>"


def test_a_file_branch_extracts_to_a_folder_even_for_one_asset(
    two_packs, monkeypatch, qapp, picks, tmp_path
):
    """The item that was pressed asked for a folder, so a folder it gets."""
    on_screen(two_packs, qapp)
    picks.choose = [str(tmp_path)]
    one_asset = branch(two_packs, "wozek lxd2.cdp")
    items = menu_of(two_packs, two_packs.file_tree, branch_point(two_packs, one_asset), monkeypatch)

    press(items, "Extract as individual CDPs...")
    wait_for_extraction(two_packs, qapp)

    assert picks.asked[-1][0] == "folder", "not the one-file dialog"
    assert [path.name for path in tmp_path.iterdir()] == ["kuid 393457 13.cdp"]


def test_the_root_of_a_single_asset_pack_offers_the_listing_s_items(window, monkeypatch, qapp):
    """The root stands for every open pack, however little they hold."""
    window.open_paths([str(SAMPLES / "wozek lxd2.cdp")])
    wait_for_open(window)
    on_screen(window, qapp)
    root = window.file_tree.topLevelItem(0)
    items = menu_of(window, window.file_tree, branch_point(window, root), monkeypatch)

    assert list(items) == MANY
    assert items.as_group


def test_one_row_of_a_single_asset_pack_still_asks_for_one_file(
    window, monkeypatch, qapp, picks, tmp_path
):
    """The grid keeps its own rule: a row picked out is one asset's items."""
    window.open_paths([str(SAMPLES / "wozek lxd2.cdp")])
    wait_for_open(window)
    on_screen(window, qapp)
    picks.choose = [str(tmp_path / "loose.cdp")]

    items = menu_of(window, window.table, row_point(window, 0), monkeypatch)

    assert list(items) == ONE
    assert not items.as_group
    press(items, "Extract as individual CDP...")
    assert (tmp_path / "loose.cdp").exists()


def test_the_root_works_on_every_opened_file(two_packs, monkeypatch, qapp):
    on_screen(two_packs, qapp)
    root = two_packs.file_tree.topLevelItem(0)
    items = menu_of(two_packs, two_packs.file_tree, branch_point(two_packs, root), monkeypatch)
    press(items, "Copy KUID list")

    assert qapp.clipboard().text().count(",") == 5


def test_an_asset_branch_offers_that_asset_s_items(two_packs, monkeypatch, qapp):
    on_screen(two_packs, qapp)
    bogey = branch(two_packs, "wozek lxd2.cdp").child(0)
    items = menu_of(two_packs, two_packs.file_tree, branch_point(two_packs, bogey), monkeypatch)
    assert list(items) == ONE
    press(items, "Copy KUID")
    assert qapp.clipboard().text() == "<kuid:393457:13>"


def test_a_folder_inside_an_asset_offers_the_unpacking_only(two_packs, monkeypatch, qapp):
    """A folder is part of an asset, so there is one thing to ask of it."""
    on_screen(two_packs, qapp)
    shadow = branch(two_packs, "wozek lxd2.cdp").child(0).child(0)
    assert shadow.text(0) == "lxd2_shadow"
    items = menu_of(two_packs, two_packs.file_tree, branch_point(two_packs, shadow), monkeypatch)

    assert list(items) == WITHIN
    assert items.unpack is not None and not items.unpack.one_file


def test_one_file_of_an_asset_offers_the_unpacking_only(two_packs, monkeypatch, qapp):
    """A texture is part of an asset, never an asset of its own.

    It is still a file, and a file is the one thing that is asked about by name
    rather than by folder, which is what the click's own answer says.
    """
    on_screen(two_packs, qapp)
    texture = branch(two_packs, "wozek lxd2.cdp").child(0).child(0).child(1)
    assert texture.text(0) == "black.texture.txt"
    items = menu_of(two_packs, two_packs.file_tree, branch_point(two_packs, texture), monkeypatch)

    assert list(items) == WITHIN
    assert items.unpack.one_file


def test_a_click_on_an_asset_s_file_names_that_asset_but_moves_no_row(
    two_packs, monkeypatch, qapp
):
    """The click is about the asset it hangs under, and nothing else moves.

    The branch is picked out, because that is where the cursor is; the rows the
    listing has selected are left exactly where they were, because a file inside
    an asset is not a row of its own.
    """
    on_screen(two_packs, qapp)
    two_packs.file_tree.setCurrentItem(branch(two_packs, "5kuids.cdp"))
    choose_rows(two_packs, 0)
    texture = branch(two_packs, "wozek lxd2.cdp").child(0).child(0).child(1)
    items = menu_of(two_packs, two_packs.file_tree, branch_point(two_packs, texture), monkeypatch)

    assert two_packs.file_tree.currentItem().text(0) == "black.texture.txt"
    assert [asset.kuid_text for asset in items.assets] == ["<kuid:393457:13>"]
    assert [index.row() for index in two_packs.table.selectionModel().selectedRows()] == [0]


def test_a_branch_still_works_on_an_asset_filtered_out_of_the_listing(
    two_packs, monkeypatch, qapp
):
    """The branch is on screen, so the asset it stands for is still one to work on."""
    on_screen(two_packs, qapp)
    two_packs.filter_bar.filter_field.setText("track")
    assert two_packs.lbl_count.text() == "3 of 6 assets."

    bogey = branch(two_packs, "wozek lxd2.cdp").child(0)
    items = menu_of(two_packs, two_packs.file_tree, branch_point(two_packs, bogey), monkeypatch)
    press(items, "Copy KUID")
    assert qapp.clipboard().text() == "<kuid:393457:13>"


# ---------------------------------------------------------------------------
# taking one opened file off the listing
# ---------------------------------------------------------------------------
def remove_branch(window, name: str, monkeypatch, qapp) -> None:
    """Right click a file's own branch and answer it with Remove."""
    on_screen(window, qapp)
    items = menu_of(window, window.file_tree, branch_point(window, branch(window, name)), monkeypatch)
    press(items, "Remove")


def test_removing_a_file_takes_its_rows_and_its_branch(two_packs, monkeypatch, qapp):
    """One pack goes; what the other pack holds stays exactly where it was."""
    remove_branch(two_packs, "5kuids.cdp", monkeypatch, qapp)

    assert two_packs.table.rowCount() == 1
    assert two_packs.table.item(0, 0).text() == "<kuid:393457:13>"
    root = two_packs.file_tree.topLevelItem(0)
    assert [text_of(root.child(row)) for row in range(root.childCount())] == ["wozek lxd2.cdp"]
    assert two_packs.lbl_count.text() == "1 assets."
    assert two_packs.lbl_status.text() == "Removed 5kuids.cdp: 5 assets off the listing."


def test_removing_a_file_leaves_the_file_on_disk_to_be_opened_again(
    two_packs, monkeypatch, qapp
):
    """This is about the listing: the pack itself is not touched.

    Opening it again brings every row back, which is the whole point of taking a
    pack off a long listing to look at one thing.
    """
    remove_branch(two_packs, "5kuids.cdp", monkeypatch, qapp)
    assert two_packs.table.rowCount() == 1

    two_packs.open_paths([str(SAMPLES / "5kuids.cdp")])
    wait_for_open(two_packs)
    assert two_packs.lbl_count.text() == "6 assets."
    root = two_packs.file_tree.topLevelItem(0)
    assert root.childCount() == 2


def test_removing_the_file_the_listing_is_narrowed_to_shows_the_rest(
    two_packs, monkeypatch, qapp
):
    """A listing cannot stay narrowed to a pack that has just gone."""
    on_screen(two_packs, qapp)
    picked(two_packs, branch(two_packs, "5kuids.cdp"))
    assert two_packs.lbl_count.text() == "5 of 6 assets."

    remove_branch(two_packs, "5kuids.cdp", monkeypatch, qapp)

    assert two_packs.table.file_filter == ""
    assert two_packs.lbl_count.text() == "1 assets."


def test_a_filter_written_over_the_listing_survives_a_removal(two_packs, monkeypatch, qapp):
    """The box above the listing keeps what it holds, as it does for Open."""
    on_screen(two_packs, qapp)
    two_packs.filter_bar.filter_field.setText("track")
    assert two_packs.lbl_count.text() == "3 of 6 assets."

    remove_branch(two_packs, "5kuids.cdp", monkeypatch, qapp)

    assert two_packs.filter_bar.filter_field.text() == "track"
    assert two_packs.lbl_count.text() == "0 of 1 assets."


def test_removing_the_last_file_leaves_an_empty_listing(two_packs, monkeypatch, qapp):
    """Every branch goes the same way, one at a time or all at once."""
    remove_branch(two_packs, "wozek lxd2.cdp", monkeypatch, qapp)
    remove_branch(two_packs, "5kuids.cdp", monkeypatch, qapp)

    assert two_packs.table.rowCount() == 0
    assert two_packs.lbl_count.text() == "0 assets."
    assert two_packs.file_tree.topLevelItem(0).childCount() == 0


def test_remove_sits_after_a_line_at_the_end_of_a_file_branch_s_menu(
    two_packs, monkeypatch, qapp
):
    """The asset commands first, a line, then Remove: it is not one of them."""
    on_screen(two_packs, qapp)
    items = menu_of(
        two_packs, two_packs.file_tree, branch_point(two_packs, branch(two_packs, "5kuids.cdp")), monkeypatch
    )

    order = items.order
    assert order[-1].text() == "&Remove"
    assert order[-2].isSeparator()
    assert labels([action for action in order[:-2] if not action.isSeparator()]) == MANY


def test_only_a_file_branch_offers_remove(two_packs, monkeypatch, qapp):
    """The root, a kuid and a row are not one pack that could be taken away."""
    on_screen(two_packs, qapp)
    root = two_packs.file_tree.topLevelItem(0)
    assert list(menu_of(two_packs, two_packs.file_tree, branch_point(two_packs, root), monkeypatch)) == MANY

    bogey = branch(two_packs, "wozek lxd2.cdp").child(0)
    assert list(
        menu_of(two_packs, two_packs.file_tree, branch_point(two_packs, bogey), monkeypatch)
    ) == ONE

    assert list(menu_of(two_packs, two_packs.table, row_point(two_packs, 0), monkeypatch)) == ONE
    assert "Remove" not in labels(asset_menu(two_packs))


# ---------------------------------------------------------------------------
# the Asset menu is the menu a right click shows
# ---------------------------------------------------------------------------
def type_shortcut(qapp, window, key, modifiers=Qt.KeyboardModifier.ControlModifier) -> None:
    """A shortcut pressed on the keyboard over the listing.

    The listing holds the focus first, because that is where a person is when
    they press one, and a window answers its shortcuts for the widget inside it
    that holds the focus.  ``QTest`` sends the key down and up, as fingers do:
    a hand-made press with the key still counted down from the last one reads
    as one key held down, and a shortcut does not fire twice for that.
    """
    window.table.setFocus()
    qapp.processEvents()
    QTest.keyClick(window.table, key, modifiers)
    qapp.processEvents()


def written_shortcuts(window) -> dict:
    """The Asset menu's items and the shortcut printed beside each."""
    return {
        action.text().replace("&", ""): action.shortcut().toString()
        for action in asset_menu(window)
    }


def test_the_asset_menu_holds_what_a_right_click_offers(five_st, monkeypatch, qapp):
    """Same items, same words, same order, because they are the same actions."""
    on_screen(five_st, qapp)
    five_st.table.setCurrentCell(2, 0)
    right = menu_of(five_st, five_st.table, row_point(five_st, 2), monkeypatch)

    assert list(right) == ONE
    assert labels(asset_menu(five_st)) == ONE


def test_the_asset_menu_shows_the_listing_items_for_a_run_of_rows(five_st, qapp):
    on_screen(five_st, qapp)
    choose_rows(five_st, 0, 1, 2)

    assert labels(asset_menu(five_st)) == MANY


def test_a_line_separates_the_file_writing_commands_from_the_rest(five_st, monkeypatch, qapp):
    """Extracting, packing and unpacking hang below a line, one asset or a run.

    The copying, and the exporting a run adds above them, hand words over; the
    three at the bottom write files, and the menu says which is which.
    """
    on_screen(five_st, qapp)
    one = menu_of(five_st, five_st.table, row_point(five_st, 2), monkeypatch).order

    choose_rows(five_st, 0, 1)
    many = menu_of(five_st, five_st.table, row_point(five_st, 0), monkeypatch).order

    assert written_order(one) == [
        "Copy KUID",
        "Copy Asset",
        "Copy Asset details",
        "---",
        "Extract as individual CDP...",
        "Unpack files to...",
    ]
    assert written_order(many) == [
        "Copy KUID list",
        "Copy Asset list",
        "Copy Asset details",
        "---",
        "Export KUID list...",
        "Export Asset list...",
        "Export Asset details...",
        "---",
        "Extract as individual CDPs...",
        "Pack to CDP...",
        "Unpack files to...",
    ]


def test_the_asset_menu_follows_the_selection_without_being_asked(five_st, qapp):
    """The two halves trade places as the listing is picked over."""
    on_screen(five_st, qapp)
    five_st.table.setCurrentCell(0, 0)
    assert labels(asset_menu(five_st)) == ONE

    choose_rows(five_st, 0, 1)
    assert labels(asset_menu(five_st)) == MANY

    five_st.close_all()
    assert labels(asset_menu(five_st)) == ONE


def test_the_shortcuts_are_written_on_the_items_that_take_them(five_st, qapp):
    on_screen(five_st, qapp)
    five_st.table.setCurrentCell(0, 0)

    assert written_shortcuts(five_st) == {
        "Copy KUID": "Ctrl+C",
        "Copy Asset": "Ctrl+I",
        "Copy Asset details": "",
        "Extract as individual CDP...": "",
        "Unpack files to...": "",
    }


def test_the_shortcuts_are_written_on_the_run_s_items_as_well(five_st, qapp):
    """The same two keys, each on the item that does the same thing.

    Only one half of the Assets menu is ever on show, so the two items that
    share a key are never there together to compete for it.
    """
    on_screen(five_st, qapp)
    choose_rows(five_st, 0, 1)

    assert written_shortcuts(five_st) == {
        "Copy KUID list": "Ctrl+C",
        "Copy Asset list": "Ctrl+I",
        "Copy Asset details": "",
        "Export KUID list...": "",
        "Export Asset list...": "",
        "Export Asset details...": "",
        "Extract as individual CDPs...": "",
        "Pack to CDP...": "",
        "Unpack files to...": "",
    }


def test_extracting_packing_and_unpacking_have_no_shortcut_of_their_own(five_st, qapp):
    """Ctrl+X, Ctrl+P and Ctrl+U were written here twice; they are the File menu's now.

    Two items answering to one key, one of them always on show, is one key that
    cannot be trusted, so the Assets menu's extract, pack and unpack items say
    nothing and leave the three keys to the File menu's run of the same jobs.
    """
    on_screen(five_st, qapp)
    five_st.table.setCurrentCell(0, 0)
    assert menu_item(five_st, asset_menu_title(five_st), "Extract as individual CDP...").shortcut().isEmpty()
    assert menu_item(five_st, asset_menu_title(five_st), "Unpack files to...").shortcut().isEmpty()

    choose_rows(five_st, 0, 1)
    assert menu_item(five_st, asset_menu_title(five_st), "Extract as individual CDPs...").shortcut().isEmpty()
    assert menu_item(five_st, asset_menu_title(five_st), "Pack to CDP...").shortcut().isEmpty()
    assert menu_item(five_st, asset_menu_title(five_st), "Unpack files to...").shortcut().isEmpty()
    assert menu_shortcuts(five_st, "File")["Extract as individual CDPs..."] == "Ctrl+X"
    assert menu_shortcuts(five_st, "File")["Pack to CDP..."] == "Ctrl+P"
    assert menu_shortcuts(five_st, "File")["Unpack all files to..."] == "Ctrl+U"


def test_the_assets_menu_names_itself_for_what_is_selected(five_st, qapp):
    """The bar says which menu is coming: one asset, or several."""
    on_screen(five_st, qapp)
    five_st.table.setCurrentCell(0, 0)
    assert asset_menu_title(five_st) == "Asset"

    choose_rows(five_st, 0, 1, 2)
    assert asset_menu_title(five_st) == "Assets"

    five_st.table.clearSelection()
    five_st.table.setCurrentCell(3, 0)
    assert asset_menu_title(five_st) == "Asset"

    five_st.close_all()
    assert asset_menu_title(five_st) == "Asset"


def menu_item(window, title: str, label: str):
    """One item of one of the window's menus, by the words a person reads.

    Only the items on show count: a person cannot click the half of the Assets
    menu the listing is not asking for.
    """
    return next(
        action
        for action in window_menu(window, title).actions()
        if not action.isSeparator() and action.isVisible() and action.text().replace("&", "") == label
    )


def asset_item(window, label: str):
    """One item of the Assets menu, by the words a person reads."""
    return menu_item(window, asset_menu_title(window), label)


def test_an_Asset_menu_item_works_on_the_rows_selected(five_st, qapp):
    """The menu bar asks about the listing the way a right click does."""
    on_screen(five_st, qapp)
    choose_rows(five_st, 1, 2)

    asset_item(five_st, "Copy KUID list").trigger()

    assert qapp.clipboard().text() == "<kuid:5699:3200131>,<kuid:303030:10092>"


def test_an_Asset_menu_item_of_one_asset_works_on_the_current_row(five_st, qapp):
    on_screen(five_st, qapp)
    five_st.table.setCurrentCell(2, 0)

    asset_item(five_st, "Copy Asset").trigger()

    assert qapp.clipboard().text() == "<kuid:303030:10092> Al_trava_2"


def test_a_branch_shows_its_own_items_while_the_listing_points_at_one(
    five_st, monkeypatch, qapp
):
    """The Asset menu hides the run's items; a branch's menu must not inherit that.

    So the check is made while the menu is open, which is the only moment a
    person can see it.
    """
    on_screen(five_st, qapp)
    five_st.table.setCurrentCell(0, 0)
    assert labels(asset_menu(five_st)) == ONE

    on_show: list[list[bool]] = []

    def look_while_open(menu, _at):
        # only the asset commands are hidden and shown again; a file branch's
        # menu also carries its own Remove, which is always on show
        on_show.append(
            [
                action.isVisible()
                for action in menu.actions()
                if not action.isSeparator() and action in five_st._many_items
            ]
        )

    monkeypatch.setattr(QMenu, "exec", look_while_open)
    five_st._tree_menu(branch_point(five_st, branch(five_st, "5kuids.cdp")))

    assert on_show == [[True] * len(MANY)]


def test_the_kuid_shortcut_copies_the_asset_the_listing_points_at(five_st, qapp):
    """Ctrl+C is the Asset menu's "Copy KUID", shortcuts and all."""
    on_screen(five_st, qapp)
    five_st.table.setCurrentCell(3, 0)

    type_shortcut(qapp, five_st, Qt.Key.Key_C)

    assert qapp.clipboard().text() == "<kuid:5699:320014>"


def test_the_asset_shortcut_copies_that_asset_s_kuid_and_name(five_st, qapp):
    """Ctrl+I is "Copy Asset": the kuid and the name together."""
    on_screen(five_st, qapp)
    qapp.clipboard().setText("left alone")
    five_st.table.setCurrentCell(0, 0)

    type_shortcut(qapp, five_st, Qt.Key.Key_I)

    assert qapp.clipboard().text() == "<kuid:303030:10091> Al_trava_1"


def test_the_extract_shortcut_writes_every_opened_pack(two_packs, qapp, picks, tmp_path):
    """Ctrl+X is the File menu's command, so a row picked out changes nothing.

    The key used to be written on the Assets menu's extract item as well, and
    over one row it asked for a single file; it belongs to the file now, and one
    pack's worth or six, it asks for the folder they are all written into.
    """
    on_screen(two_packs, qapp)
    two_packs.table.setCurrentCell(0, 0)
    picks.choose = [str(tmp_path)]

    type_shortcut(qapp, two_packs, Qt.Key.Key_X)
    wait_for_extraction(two_packs, qapp)

    assert picks.asked[-1][0] == "folder", "the folder dialog, not the one-file dialog"
    assert len(list(tmp_path.iterdir())) == 6


def test_the_whole_listing_is_extracted_from_the_File_menu(five_st, qapp, picks, tmp_path):
    """The File menu's extract item, clicked rather than keyed."""
    on_screen(five_st, qapp)
    picks.choose = [str(tmp_path)]

    menu_item(five_st, "File", "Extract as individual CDPs...").trigger()
    wait_for_extraction(five_st, qapp)

    assert len(list(tmp_path.iterdir())) == 5


def test_the_kuid_shortcut_copies_the_kuids_of_a_run_of_rows(five_st, qapp):
    """The same Ctrl+C over a run of rows is the run's "Copy KUID list"."""
    on_screen(five_st, qapp)
    choose_rows(five_st, 0, 1, 2)

    type_shortcut(qapp, five_st, Qt.Key.Key_C)

    assert qapp.clipboard().text() == (
        "<kuid:303030:10091>,<kuid:5699:3200131>,<kuid:303030:10092>"
    )


def test_the_asset_shortcut_copies_a_run_of_rows_one_per_line(five_st, qapp):
    on_screen(five_st, qapp)
    choose_rows(five_st, 0, 1)

    type_shortcut(qapp, five_st, Qt.Key.Key_I)

    assert qapp.clipboard().text() == (
        "<kuid:303030:10091> Al_trava_1" + os.linesep
        + "<kuid:5699:3200131> 0wires 0 pylons cat bridge1" + os.linesep
    )


def test_the_file_menu_lists_every_opened_pack_whatever_is_selected(
    two_packs, picks, tmp_path
):
    """A run of rows picked out is the Assets menu's business, not the File's.

    The listing is narrowed by a filter as well, to say the same thing there:
    the File menu is about the opened packs, which is the root of the tree.
    """
    choose_rows(two_packs, 0, 1)
    two_packs.filter_bar.filter_field.setText("track")
    kuids, names = tmp_path / "kuids.txt", tmp_path / "assets.txt"
    picks.choose = [str(kuids), str(names)]

    menu_item(two_packs, "File", "Export KUID list...").trigger()
    menu_item(two_packs, "File", "Export Asset list...").trigger()

    assert kuids.read_text(encoding="utf-8").count(",") == 5
    assert len(names.read_text(encoding="utf-8").splitlines()) == 6


def test_the_edit_menu_copies_every_opened_pack_whatever_is_selected(
    two_packs, qapp
):
    """The same rule on the clipboard: all six lines, not the two rows picked."""
    choose_rows(two_packs, 0, 1)

    menu_item(two_packs, "Edit", "Copy Asset details").trigger()

    rows = list(csv.reader(io.StringIO(qapp.clipboard().text())))
    assert len(rows) == 6
    assert rows[0][0] == "<kuid:303030:10091>"


def test_an_empty_listing_is_not_written_and_not_asked_for(window, picks):
    """Nothing open says so once, and does not open a dialog to find out."""
    for label in ("Export KUID list...", "Export Asset list...", "Export Asset details..."):
        menu_item(window, "File", label).trigger()

    assert picks.asked == []
    assert window.lbl_status.text() == "There is nothing to export."


def test_an_empty_listing_is_not_copied(window, qapp):
    """The clipboard of an empty listing is left exactly as it was."""
    qapp.clipboard().setText("left alone")
    for label in ("Copy KUID list", "Copy Asset list", "Copy Asset details"):
        menu_item(window, "Edit", label).trigger()

    assert qapp.clipboard().text() == "left alone"
    assert window.lbl_status.text() == "There is nothing to copy."


def test_the_file_menu_extract_of_an_empty_listing_says_there_is_nothing(window, picks, tmp_path):
    picks.choose = [str(tmp_path)]
    menu_item(window, "File", "Extract as individual CDPs...").trigger()

    assert not window.run_kind
    assert "There is nothing to extract." in window.lbl_status.text()


# ---------------------------------------------------------------------------
# the settings box: what it shows, and what it writes
# ---------------------------------------------------------------------------
def the_ok_button(dialog: SettingsDialog):
    for button in dialog.findChildren(QDialogButtonBox):
        return button.button(QDialogButtonBox.StandardButton.Ok)
    raise AssertionError("the settings dialog has no OK button")


def test_the_settings_dialog_shows_what_a_name_would_look_like(qapp):
    dialog = SettingsDialog(kept.Settings(kept.settings_file()))
    assert "<b>kuid 474195 10010.cdp</b>" in dialog.preview.text()

    dialog.pattern.setText("$kuid_$username")
    assert "<b>kuid 474195 10010_Class 55 090 Deltic.cdp</b>" in dialog.preview.text()

    dialog.underscores.setChecked(True)
    assert "<b>kuid_474195_10010_Class_55_090_Deltic.cdp</b>" in dialog.preview.text()


def test_the_settings_dialog_writes_nothing_until_OK_is_pressed(qapp):
    dialog = SettingsDialog(kept.Settings(kept.settings_file()))
    dialog.underscores.setChecked(True)
    dialog.reject()
    assert not kept.settings_file().exists()


def test_the_settings_dialog_writes_what_is_on_screen_when_OK_is_pressed(qapp):
    dialog = SettingsDialog(kept.Settings(kept.settings_file()))
    dialog.pattern.setText("$username_$build")
    dialog.underscores.setChecked(True)
    dialog.config_text.setChecked(True)
    the_ok_button(dialog).click()

    assert json.loads(kept.settings_file().read_text(encoding="utf-8")) == {
        "file_name_pattern": "$username_$build",
        "file_use_underscores": True,
        "file_use_kuid2": False,
        "unpack_config_text": True,
        "resolve_authors": False,
    }


def test_a_blank_pattern_in_the_settings_dialog_still_names_something(qapp):
    """A name of nothing at all would put an asset in a file called ".cdp"."""
    dialog = SettingsDialog(kept.Settings(kept.settings_file()))
    dialog.pattern.setText("")
    assert dialog._chosen_pattern() == "$kuid"


def test_the_settings_dialog_lists_the_placeholders_it_understands(qapp):
    dialog = SettingsDialog(kept.Settings(kept.settings_file()))
    for placeholder in ("$kuid", "$username", "$build"):
        assert placeholder in dialog.placeholders.text()


# ---------------------------------------------------------------------------
# the one question a first run asks
# ---------------------------------------------------------------------------
#: the window's own question, as it is before the settings fixture switches it
#: off for the rest of the run
_ASK_AT_FIRST_RUN = CdpWindow._ask_about_author_names


class _Consent:
    """What the first-run box was asked, and which button was pressed."""

    def __init__(self) -> None:
        #: the buttons pressed, in the order the boxes were asked
        self.press: list[BUTTONS] = []
        #: one entry per box: its title and what it said
        self.asked: list[tuple[str, str]] = []

    def press_box(self, box) -> BUTTONS:
        self.asked.append((box.windowTitle(), box.text()))
        return self.press.pop(0) if self.press else BUTTONS.No


@pytest.fixture
def consent(monkeypatch):
    """The first-run box, put back and answered from ``press``.

    Every other test has the box switched off at the window, because a box that
    waits for a button waits forever in a test run; these ones put the window's
    own question back and press what ``press`` holds.  With nothing left in the
    list the box is answered No, which is the answer that keeps the feature off.
    """
    answers = _Consent()
    monkeypatch.setattr(CdpWindow, "_ask_about_author_names", _ASK_AT_FIRST_RUN)
    monkeypatch.setattr(QMessageBox, "exec", lambda box: answers.press_box(box))
    return answers


def test_a_first_run_asks_about_the_author_names(consent, qapp):
    """The box says what goes to Auran, what is cached, and where to change one's mind."""
    consent.press = [BUTTONS.Yes]
    CdpWindow().close()

    title, text = consent.asked[0]
    assert title == "Privacy notice"
    for phrase in ("Auran", "user IDs", "locally cached", "Edit -> Settings"):
        assert phrase in text, phrase
    assert "Do you agree to turn this feature on?" in text


def test_nothing_is_asked_of_a_second_run(consent, qapp):
    """A settings file that holds an answer needs no box, either way it went."""
    CdpWindow().close()  # the box, unanswered, is a No
    assert len(consent.asked) == 1
    written = json.loads(kept.settings_file().read_text(encoding="utf-8"))
    assert written["resolve_authors"] is False

    second = CdpWindow()
    second.close()
    assert len(consent.asked) == 1, "asked once, and the answer kept"
    assert second.settings.resolve_authors is False


def test_saying_yes_turns_the_lookup_on(consent, qapp):
    consent.press = [BUTTONS.Yes]
    window = CdpWindow()
    window.close()

    written = json.loads(kept.settings_file().read_text(encoding="utf-8"))
    assert written["resolve_authors"] is True
    assert kept.Settings().resolve_authors is True
    assert kept.Settings().remembers("resolve_authors")


def test_closing_the_box_without_answering_is_a_no(consent, qapp):
    """The button already picked is the safe one."""
    window = CdpWindow()
    window.close()

    assert window.settings.resolve_authors is False
    assert not window.author_worker, "nothing is asking for a pack nobody agreed to"


def test_the_answer_is_in_before_the_handed_files_are_read(consent, qapp, monkeypatch):
    """A file named on the command line is opened after the question is settled."""
    consent.press = [BUTTONS.No]
    answers_at_the_time: list[bool] = []

    def hold_on(win, _paths):
        answers_at_the_time.append(win.settings.resolve_authors)

    monkeypatch.setattr(CdpWindow, "open_paths", hold_on)
    window = CdpWindow([str(SAMPLES / "5kuids.cdp")])
    window.close()

    assert answers_at_the_time == [False], "asked before anything can be asked of Auran"


# ---------------------------------------------------------------------------
# who made what: the names, and the table they are kept in
# ---------------------------------------------------------------------------
@pytest.fixture
def page(monkeypatch):
    """The Auran profile page, answered from a dict instead of the internet.

    ``names`` is what the page knows about an id; an id it has not been told
    about answers NOT FOUND, and an id in ``lost`` is a request that never gets
    an answer at all.  What was asked is left in ``asked``, because what matters
    here is as much the ids that were not asked about as the ones that were.
    """

    class Answered:
        def __init__(self) -> None:
            self.asked: list[int] = []
            self.names: dict[int, tuple[str, int]] = {}
            self.lost: list[int] = []

        def __call__(self, user_id: int):
            self.asked.append(user_id)
            if user_id in self.lost:
                raise OSError("no route to the server")
            return self.names.get(user_id)

    answered = Answered()
    monkeypatch.setattr(lookup_runs, "lookup", answered)
    monkeypatch.setattr(lookup_runs, "PAUSE", 0.0)
    return answered


def wait_for_names(win) -> None:
    """Let the lookup run finish, and its answers in, as a person would wait."""
    assert win.author_worker is not None, "no lookup was started"
    win.author_worker.wait(10000)
    app = QApplication.instance()
    assert app is not None
    app.processEvents()


def opened_with_names(window, page, known: dict | None = None, lost=()) -> "CdpWindow":
    """The five-asset sample, opened with the names asked for and waited for.

    The sample has two authors - ``#303030`` and ``#5699`` - which is enough to
    show a name, a number the page has no account for, and a number that was
    never asked about.
    """
    page.names.update(known or {})
    page.lost.extend(lost)
    window.settings.resolve_authors = True
    window.open_paths([str(SAMPLES / "5kuids.cdp")])
    wait_for_open(window)
    wait_for_names(window)
    return window


def author_texts(win) -> list[str]:
    """What the Author column says for every row, top to bottom."""
    return [win.table.item(row, COL_AUTHOR).text() for row in range(win.table.rowCount())]


def test_the_author_names_are_a_number_until_they_are_asked_for(five_st, page):
    assert page.asked == []
    assert set(author_texts(five_st)) == {"#303030", "#5699"}


def test_an_account_name_takes_the_place_of_the_number(window, page):
    opened_with_names(window, page, {303030: ("Al Trava", 300030)})
    assert author_texts(window) == ["Al Trava", "#5699", "Al Trava", "#5699", "#5699"]


def test_every_author_in_the_listing_is_asked_about_once(window, page):
    opened_with_names(window, page)
    assert sorted(page.asked) == [5699, 303030]


def test_an_author_the_page_has_no_account_for_keeps_its_number(window, page):
    opened_with_names(window, page)
    assert set(author_texts(window)) == {"#303030", "#5699"}
    assert "1 author name found" not in window.lbl_status.text()


def test_the_names_that_were_found_are_said_once_the_asking_is_through(window, page):
    opened_with_names(window, page, {303030: ("Al Trava", 300030)})
    assert window.lbl_status.text() == "1 author name found, 1 unknown."


def test_a_request_that_gets_no_answer_leaves_the_number_and_says_why(window, page):
    opened_with_names(window, page, lost=[303030, 5699])
    assert set(author_texts(window)) == {"#303030", "#5699"}
    assert "no route to the server" in window.lbl_status.text()


def test_an_answer_that_never_arrives_is_told_apart_from_an_unknown(window, page):
    opened_with_names(window, page, {303030: ("Al Trava", 300030)}, lost=[5699])
    assert window.lbl_status.text() == "1 author name found, 1 not answered."


def test_a_name_learned_once_is_kept_for_the_next_window(page, window):
    opened_with_names(window, page, {303030: ("Al Trava", 300030)})

    again = name_cache.AuthorCache()
    assert again.name(303030) == "Al Trava"
    assert again.name(5699) == "", "an id with no account is not written down"


def test_a_number_already_on_the_table_is_never_asked_about(qapp, page):
    known = name_cache.AuthorCache()
    known.add(303030, "Al Trava", 300030)
    known.save()

    win = CdpWindow()
    win.settings.resolve_authors = True
    win.open_paths([str(SAMPLES / "5kuids.cdp")])
    wait_for_open(win)
    wait_for_names(win)

    assert page.asked == [5699]
    assert author_texts(win) == ["Al Trava", "#5699", "Al Trava", "#5699", "#5699"]
    win.close()


def test_the_author_table_is_a_file_beside_the_settings():
    assert name_cache.authors_file() == kept.settings_file().parent / "local_assets.tdx"


def test_an_author_id_that_is_not_an_account_is_named_without_asking(qapp, page):
    """``#0``, ``#-2`` and the rest of the negatives are settled on the spot."""
    page.names[303030] = ("barry_trainz", 273030)
    win = CdpWindow()
    win.settings.resolve_authors = True
    win.table.set_assets(
        [
            Asset(kuid=Kuid("<kuid:0:100503>"), source=Path("built-in.cdp")),
            Asset(kuid=Kuid("<kuid:-2:100503>"), source=Path("built-in.cdp")),
            Asset(kuid=Kuid("<kuid:-1:100503>"), source=Path("built-in.cdp")),
            Asset(kuid=Kuid("<kuid:16777400:123456>"), source=Path("broken.cdp")),
            Asset(kuid=Kuid("<kuid:303030:10091>"), source=Path("5kuids.cdp")),
        ]
    )
    win._start_author_lookup()
    wait_for_names(win)

    assert page.asked == [303030], "an id that is nobody is not worth a request"
    assert author_texts(win) == ["-", "unknown", "Auran", "Auran", "barry_trainz"]
    win.close()


def test_turning_the_names_off_puts_the_numbers_back(window, page, monkeypatch):
    opened_with_names(
        window, page, {303030: ("Al Trava", 300030), 5699: ("wx_route", 5699)}
    )
    assert set(author_texts(window)) == {"Al Trava", "wx_route"}

    def close_the_box_turning_it_off(box):
        box.settings.resolve_authors = False

    monkeypatch.setattr(SettingsDialog, "exec", close_the_box_turning_it_off)
    window.open_settings()

    assert set(author_texts(window)) == {"#303030", "#5699"}
    assert window.author_worker.isRunning() is False


def test_an_emptied_table_asks_for_the_names_again(window, page, monkeypatch):
    opened_with_names(window, page, {303030: ("Al Trava", 300030)})
    assert sorted(page.asked) == [5699, 303030]

    def close_the_box_emptying_it(box):
        box.authors.clear()

    monkeypatch.setattr(SettingsDialog, "exec", close_the_box_emptying_it)
    window.open_settings()
    wait_for_names(window)

    assert sorted(page.asked) == [5699, 5699, 303030, 303030]
    assert "Al Trava" in author_texts(window)


# ---------------------------------------------------------------------------
# the settings box, and the name table
# ---------------------------------------------------------------------------
def test_the_settings_box_ticks_the_author_names_as_the_setting_has_them(qapp):
    dialog = SettingsDialog(kept.Settings(kept.settings_file()))
    assert not dialog.resolve_authors.isChecked()

    dialog.resolve_authors.setChecked(True)
    the_ok_button(dialog).click()

    assert json.loads(kept.settings_file().read_text(encoding="utf-8"))["resolve_authors"]


def test_the_settings_box_says_what_is_on_the_name_table(qapp, tmp_path):
    table = tmp_path / "local_assets.tdx"
    names = name_cache.AuthorCache(table)
    names.add(474195, "VVMM", 444195)
    names.save()

    dialog = SettingsDialog(kept.Settings(kept.settings_file()), None, names)
    assert "local_assets.tdx holds 1 account name" in dialog.cache_note.text()


def test_the_settings_box_says_so_when_no_name_is_known_yet(qapp, tmp_path):
    dialog = SettingsDialog(
        kept.Settings(kept.settings_file()),
        None,
        name_cache.AuthorCache(tmp_path / "local_assets.tdx"),
    )
    assert "No account names are known yet" in dialog.cache_note.text()


def test_the_clear_button_waits_for_OK_like_everything_else(qapp, tmp_path):
    table = tmp_path / "local_assets.tdx"
    names = name_cache.AuthorCache(table)
    names.add(474195, "VVMM", 444195)
    names.save()

    dialog = SettingsDialog(kept.Settings(kept.settings_file()), None, names)
    dialog.clear_cache.click()

    assert table.is_file(), "nothing is deleted before OK is pressed"
    assert "OK will delete" in dialog.cache_note.text()
    assert dialog.clear_cache.text() == "Keep the cache"

    dialog.reject()
    assert table.is_file(), "a box closed without OK changes nothing"


def test_OK_after_the_clear_button_takes_the_table_away(qapp, tmp_path):
    table = tmp_path / "local_assets.tdx"
    names = name_cache.AuthorCache(table)
    names.add(474195, "VVMM", 444195)
    names.save()

    dialog = SettingsDialog(kept.Settings(kept.settings_file()), None, names)
    dialog.clear_cache.click()
    the_ok_button(dialog).click()

    assert not table.exists()
    assert len(names) == 0


# ---------------------------------------------------------------------------
# the window, and what it remembers
# ---------------------------------------------------------------------------
def test_the_window_remembers_the_size_it_was_closed_at(qapp):
    win = CdpWindow()
    win.resize(640, 400)
    win.close()

    written = json.loads(kept.settings_file().read_text(encoding="utf-8"))
    assert written["window_width"] == 640
    assert written["window_height"] == 400
    assert written["window_maximized"] is False

    again = CdpWindow()
    assert (again.width(), again.height()) == (640, 400)
    assert not again.isMaximized()
    again.close()


def test_a_window_left_maximized_comes_back_maximized(qapp):
    """Maximized is remembered beside the size, and takes precedence."""
    win = CdpWindow()
    win.resize(640, 400)
    on_screen(win, qapp)
    win.showMaximized()
    qapp.processEvents()
    assert win.isMaximized(), "the window has to really be maximized to be remembered so"
    normal = (win.normalGeometry().width(), win.normalGeometry().height())
    maximized = (win.width(), win.height())
    win.close()

    written = json.loads(kept.settings_file().read_text(encoding="utf-8"))
    assert written["window_maximized"] is True
    assert (written["window_width"], written["window_height"]) == normal, (
        "what is kept is the size the window goes back to, not the screen's size"
    )
    assert normal != maximized

    again = CdpWindow()
    on_screen(again, qapp)
    assert again.isMaximized()

    again.showNormal()
    qapp.processEvents()
    assert (again.width(), again.height()) == normal
    again.close()


def test_the_about_box_names_the_version_that_is_running(five_st, monkeypatch):
    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: shown.append(self.text()) or 1)
    five_st.show_about()
    assert __version__ in shown[0]
    assert resources.DISPLAY_NAME in shown[0]


# ---------------------------------------------------------------------------
# the app's own strings and files
# ---------------------------------------------------------------------------
def test_the_icon_is_findable_from_a_source_checkout():
    assert resources.resource_path(resources.ICON_FILE), "the .ico has to be findable"
    assert resources.window_icon() is not None


def test_the_about_text_names_the_program_and_where_it_lives():
    from cdpexplorer.gui.about import about_html

    html = about_html()
    assert resources.DISPLAY_NAME in html
    assert resources.HOME_URL in html
    assert __version__ in html

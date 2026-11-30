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

import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import QMimeData, Qt, QUrl  # noqa: E402
from PyQt6.QtGui import QDropEvent  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QApplication,
    QDialogButtonBox,
    QFileDialog,
    QHeaderView,
    QMessageBox,
    QTreeWidget,
)

from cdpexplorer import __version__  # noqa: E402
from cdpexplorer import settings as kept  # noqa: E402
from cdpexplorer.asset import COLUMNS, COL_ERA, GRID_COLUMNS  # noqa: E402
from cdpexplorer.gui import CdpWindow, resources  # noqa: E402
from cdpexplorer.gui.window import _OPEN_SUFFIXES  # noqa: E402
from cdpexplorer.gui.settings_dialog import SettingsDialog  # noqa: E402

SAMPLES = Path(__file__).parent / "test_files"


@pytest.fixture(scope="session")
def qapp():
    """One application for the whole run: Qt lets there be only one."""
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def settings_folder(monkeypatch, tmp_path_factory):
    """The folder the program keeps its own files in, moved to a scratch folder."""
    folder = tmp_path_factory.mktemp("settings")
    monkeypatch.setattr(kept, "config_dir", lambda: folder)
    return folder


@pytest.fixture
def window(qapp):
    win = CdpWindow()
    yield win
    win.close()


@pytest.fixture
def five_st(window):
    """A window with the five-asset sample already opened in it."""
    window.open_path(str(SAMPLES / "5st.cdp"))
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
        #: one entry per question: which dialog, what it was titled, what it
        #: was offering to start from, and what kinds it was offering to show
        self.asked: list[tuple[str, str, str, str]] = []

    def _answer(self) -> str:
        return self.choose.pop(0) if self.choose else ""

    def ask_many(self, parent, title, start, filters="", *args, **kwargs):
        """The list of files asked for, as the dialog would return them."""
        self.asked.append(("many", title, str(start), filters))
        chosen = self._answer()
        return ([chosen] if chosen else []), ""

    def ask_name(self, parent, title, start, filters="", *args, **kwargs):
        self.asked.append(("save", title, str(start), filters))
        return self._answer(), ""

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


def test_the_menus_hold_the_commands_the_old_program_had(window):
    """Somebody who used the old version should find everything where they left it."""
    menus = [action.text().replace("&", "") for action in window.menuBar().actions()]
    assert menus == ["File", "Edit", "Asset", "Help"]

    items = {
        action.text().replace("&", "")
        for menu in window.menuBar().actions()
        for action in menu.menu().actions()
    }
    for command in [
        "Open file...",
        "Export as CSV...",
        "Close all",
        "Copy KUID list",
        "Copy asset list",
        "Settings...",
        "Copy KUID",
        "Copy asset info",
        "Extract as CDP...",
        "Extract all as CDP...",
        "About...",
    ]:
        assert command in items, command


# ---------------------------------------------------------------------------
# opening a file
# ---------------------------------------------------------------------------
def test_opening_a_pack_lists_every_asset_it_holds(five_st):
    assert five_st.table.rowCount() == 5
    assert five_st.lbl_count.text() == "5 assets."
    assert "5 assets from 5st.cdp" in five_st.lbl_status.text()


def test_the_columns_hold_what_the_pack_says(five_st):
    assert five_st.table.item(0, 0).text() == "<kuid:303030:10091>"
    assert five_st.table.item(0, 1).text() == "Al_trava_1"
    assert five_st.table.item(0, 2).text() == "scenery"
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
    five_st.open_path(str(SAMPLES / "kuid 393457 13.cdp"))
    assert five_st.table.rowCount() == 6
    assert five_st.lbl_count.text() == "6 assets."


def test_a_pack_that_cannot_be_read_says_why_and_lists_nothing(window, said, tmp_path):
    broken = tmp_path / "not-a-pack.cdp"
    broken.write_bytes(b"not a chump at all")

    assert not window.open_path(str(broken))
    assert window.table.rowCount() == 0
    assert said[0][0] == "warning"
    assert "not a CDP file" in said[0][2]
    assert "not-a-pack.cdp" in window.lbl_status.text()


def test_a_pack_named_on_the_command_line_is_opened_at_once(qapp):
    win = CdpWindow([str(SAMPLES / "5st.cdp")])
    assert win.table.rowCount() == 5
    win.close()


def test_a_pack_that_is_not_there_is_reported_and_the_window_still_opens(qapp, said):
    win = CdpWindow(["no such pack.cdp"])
    assert win.table.rowCount() == 0
    assert said, "the reason still has to be said"
    win.close()


def test_the_open_dialog_adds_what_it_was_answered_with(window, picks):
    picks.choose = [str(SAMPLES / "5st.cdp")]
    window.add_files()

    assert window.table.rowCount() == 5
    assert picks.asked[0][0] == "many"


def test_the_open_dialog_offers_both_kinds_at_once_first(window, picks):
    """One entry for anything the window reads, then each kind on its own."""
    picks.choose = [str(SAMPLES / "5st.cdp")]
    window.add_files()

    entries = picks.asked[0][3].split(";;")
    label, _, patterns = entries[0].partition(" (")
    assert (label, patterns.rstrip(")")) == ("All supported files", "*.cdp *.chump")
    assert entries[1] == "Trainz CDP files (*.cdp)"
    assert entries[2] == "Chump files (*.chump)"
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
    window.dropEvent(dropped(window, SAMPLES / "5st.cdp"))
    assert window.table.rowCount() == 5


def test_two_files_can_be_dropped_at_once(window):
    window.dropEvent(dropped(window, SAMPLES / "5st.cdp", SAMPLES / "kuid 393457 13.cdp"))
    assert window.table.rowCount() == 6


def test_dropping_something_that_is_not_a_pack_does_nothing(window, five_st):
    window.dropEvent(dropped(window, SAMPLES / "5st.csv"))
    assert five_st.table.rowCount() == 5


def test_close_all_empties_the_listing(five_st):
    five_st.close_all()
    assert five_st.table.rowCount() == 0
    assert five_st.lbl_count.text() == "0 assets."


# ---------------------------------------------------------------------------
# sorting and filtering
# ---------------------------------------------------------------------------
def test_sorting_a_column_moves_the_whole_row(five_st):
    five_st.table.sortItems(1)
    assert five_st.table.item(0, 1).text() == "0wires 0 pylons cat bridge1"
    assert five_st.table.item(0, 0).text() == "<kuid:5699:3200131>"


def test_the_short_columns_snap_to_the_text_they_hold(five_st):
    """KUID through Region fit themselves; Era and Description do not."""
    header = five_st.table.horizontalHeader()
    for name in ("KUID", "Username", "Kind", "Class", "Build", "Region"):
        mode = header.sectionResizeMode(COLUMNS.index(name))
        assert mode == QHeaderView.ResizeMode.ResizeToContents, name
    for name in ("Era", "Description"):
        assert header.sectionResizeMode(COLUMNS.index(name)) == QHeaderView.ResizeMode.Interactive, name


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
    five_st.table.sortItems(4)
    builds = [five_st.table.item(row, 4).text() for row in range(five_st.table.rowCount())]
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
    five_st.open_path(str(SAMPLES / "kuid 393457 13.cdp"))  # a bogey
    assert five_st.lbl_count.text() == "2 of 6 assets."


def test_clearing_the_listing_keeps_the_filter_written_in_the_box(five_st):
    five_st.filter_bar.filter_field.setText("track")
    five_st.close_all()
    assert five_st.filter_bar.filter_field.text() == "track"
    five_st.open_path(str(SAMPLES / "5st.cdp"))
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


def test_every_opened_file_hangs_under_the_root_in_the_order_it_was_opened(five_st):
    five_st.open_path(str(SAMPLES / "kuid 393457 13.cdp"))
    root = five_st.file_tree.topLevelItem(0)
    assert [text_of(root.child(i)) for i in range(root.childCount())] == [
        "5st.cdp",
        "kuid 393457 13.cdp",
    ]


def test_each_file_branch_holds_its_assets_by_kuid(five_st):
    five_st.open_path(str(SAMPLES / "kuid 393457 13.cdp"))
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


def test_an_asset_branch_holds_its_folders_and_files_in_the_packs_order(five_st):
    five_st.open_path(str(SAMPLES / "kuid 393457 13.cdp"))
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


def test_the_tree_empties_with_the_listing(five_st):
    five_st.close_all()
    root = five_st.file_tree.topLevelItem(0)
    assert root.childCount() == 0


def test_picking_an_assets_kuid_in_the_tree_selects_its_row(five_st):
    root = five_st.file_tree.topLevelItem(0)
    kuid_item = root.child(0).child(2)  # 5st.cdp, <kuid:303030:10092>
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
    five_st.open_path(str(SAMPLES / "kuid 393457 13.cdp"))
    five_st.tree_filter_bar.filter_field.setText("5st")
    root = five_st.file_tree.topLevelItem(0)
    assert not root.child(0).isHidden()
    assert root.child(1).isHidden()
    assert not root.isHidden()  # the fixed root always stands


def test_naming_a_file_inside_an_asset_keeps_the_branch_to_it(five_st):
    five_st.open_path(str(SAMPLES / "kuid 393457 13.cdp"))
    five_st.tree_filter_bar.filter_field.setText("lxd2_shadow.im")
    bogey = five_st.file_tree.topLevelItem(0).child(1).child(0)
    shadow = bogey.child(0)
    assert text_of(shadow) == "lxd2_shadow"
    assert not bogey.isHidden() and bogey.isExpanded()
    assert not shadow.isHidden() and shadow.isExpanded()
    assert visible(shadow) == ["lxd2_shadow.im"]
    assert visible(bogey) == ["lxd2_shadow"]


def test_naming_a_folder_keeps_everything_hanging_under_it(five_st):
    five_st.open_path(str(SAMPLES / "kuid 393457 13.cdp"))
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
    five_st.open_path(str(SAMPLES / "kuid 393457 13.cdp"))
    bogey = five_st.file_tree.topLevelItem(0).child(1).child(0)
    bogey.setExpanded(True)  # opened by hand
    five_st.tree_filter_bar.filter_field.setText("black.tga")
    five_st.tree_filter_bar.filter_field.setText("")
    assert not bogey.isHidden()
    assert bogey.isExpanded()
    untouched = five_st.file_tree.topLevelItem(0).child(0).child(0)
    assert not untouched.isExpanded()  # never opened by hand, so still shut


def test_the_files_filter_applies_to_a_file_opened_after_it_was_written(five_st):
    five_st.tree_filter_bar.filter_field.setText("kuid 393457")
    five_st.open_path(str(SAMPLES / "kuid 393457 13.cdp"))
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
    five_st.open_path(str(SAMPLES / "kuid 393457 13.cdp"))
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
    picked(two_packs, branch(two_packs, "5st.cdp"))
    assert two_packs.lbl_count.text() == "5 of 6 assets."
    for row in range(two_packs.table.rowCount()):
        if not two_packs.table.isRowHidden(row):
            assert two_packs.table.asset_at(row).source.name == "5st.cdp"


def test_picking_the_other_file_shows_the_other_assets(two_packs):
    picked(two_packs, branch(two_packs, "kuid 393457 13.cdp"))
    assert two_packs.lbl_count.text() == "1 of 6 assets."
    shown = [
        two_packs.table.asset_at(row).kuid_text
        for row in range(two_packs.table.rowCount())
        if not two_packs.table.isRowHidden(row)
    ]
    assert shown == ["<kuid:393457:13>"]


def test_picking_anything_under_a_file_narrows_to_that_file(two_packs):
    bogey = branch(two_packs, "kuid 393457 13.cdp").child(0)
    picked(two_packs, bogey)  # the kuid itself
    assert two_packs.lbl_count.text() == "1 of 6 assets."
    picked(two_packs, branch(two_packs, "5st.cdp"))
    assert two_packs.lbl_count.text() == "5 of 6 assets."
    folder = branch(two_packs, "5st.cdp").child(1).child(0)  # the "b" folder
    assert folder.text(0) == "b"
    picked(two_packs, folder)
    assert two_packs.lbl_count.text() == "5 of 6 assets."
    picked(two_packs, folder.child(0))  # one file inside it
    assert two_packs.lbl_count.text() == "5 of 6 assets."


def test_picking_the_root_shows_every_opened_file_again(two_packs):
    picked(two_packs, branch(two_packs, "5st.cdp"))
    picked(two_packs, two_packs.file_tree.topLevelItem(0))
    assert two_packs.lbl_count.text() == "6 assets."
    assert not any(two_packs.table.isRowHidden(row) for row in range(6))


def test_picking_a_file_says_so_in_the_status_line(two_packs):
    picked(two_packs, branch(two_packs, "kuid 393457 13.cdp"))
    assert two_packs.lbl_status.text() == "Showing only the assets from kuid 393457 13.cdp."
    picked(two_packs, two_packs.file_tree.topLevelItem(0))
    assert two_packs.lbl_status.text() == "Showing all opened files."


def test_a_picked_file_and_a_written_filter_narrow_the_listing_together(two_packs):
    two_packs.filter_bar.filter_field.setText("track")
    assert two_packs.lbl_count.text() == "3 of 6 assets."
    picked(two_packs, branch(two_packs, "5st.cdp"))
    assert two_packs.lbl_count.text() == "3 of 6 assets."
    picked(two_packs, branch(two_packs, "kuid 393457 13.cdp"))
    assert two_packs.lbl_count.text() == "0 of 6 assets."
    two_packs.filter_bar.filter_field.setText("bogey")
    assert two_packs.lbl_count.text() == "1 of 6 assets."


def test_a_picked_file_survives_a_sort(two_packs):
    picked(two_packs, branch(two_packs, "5st.cdp"))
    two_packs.table.sortItems(1)
    assert two_packs.lbl_count.text() == "5 of 6 assets."


def test_opening_a_file_bring_back_the_whole_listing(two_packs):
    """The pack just opened is the one the eyes want, so nothing is shut out."""
    picked(two_packs, branch(two_packs, "5st.cdp"))
    two_packs.open_path(str(SAMPLES / "5st.cdp"))
    assert two_packs.lbl_count.text() == "11 assets."


def test_close_all_forgets_the_picked_file(two_packs):
    picked(two_packs, branch(two_packs, "5st.cdp"))
    two_packs.close_all()
    two_packs.open_path(str(SAMPLES / "kuid 393457 13.cdp"))
    assert two_packs.lbl_count.text() == "1 assets."


def test_picking_an_asset_selects_its_row_in_the_narrowed_listing(two_packs):
    bogey = branch(two_packs, "kuid 393457 13.cdp").child(0)
    picked(two_packs, bogey)
    assert two_packs.table.current_asset().kuid_text == "<kuid:393457:13>"
    assert two_packs.lbl_count.text() == "1 of 6 assets."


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

    five_st.copy_asset_info()
    info = qapp.clipboard().text()
    assert "Username: Al_trava_1" in info
    assert "Filename:" in info


def test_copying_with_nothing_selected_says_so(five_st, qapp):
    qapp.clipboard().setText("left alone")
    five_st.copy_kuid()
    assert qapp.clipboard().text() == "left alone"
    assert "No asset is selected" in five_st.lbl_status.text()


# ---------------------------------------------------------------------------
# the CSV export
# ---------------------------------------------------------------------------
def test_the_listing_is_written_to_the_name_the_dialog_gave(five_st, picks, tmp_path):
    target = tmp_path / "assets.csv"
    picks.choose = [str(target)]
    five_st.export_csv()

    written = target.read_bytes().decode("utf-8")
    assert written.startswith("KUID,Username,Kind")
    assert written.count("\r\n") == 6
    assert "<kuid:303030:10091>" in written


def test_the_export_dialog_starts_in_the_folder_of_the_file_that_was_opened(
    five_st, picks, tmp_path
):
    target = tmp_path / "assets.csv"
    picks.choose = [str(target)]
    five_st.export_csv()

    which, title, started_at, _ = picks.asked[0]
    assert (which, title) == ("save", "Export as CSV")
    assert Path(started_at).parent == SAMPLES
    assert started_at.endswith("assets.csv")


def test_an_export_to_a_folder_that_refuses_the_file_says_so(five_st, picks, said, tmp_path):
    in_the_way = tmp_path / "in-the-way"
    in_the_way.mkdir()
    picks.choose = [str(in_the_way)]
    five_st.export_csv()

    assert said and said[0][0] == "warning"
    assert "Could not write" in five_st.lbl_status.text()


def test_a_cancelled_export_writes_nothing(five_st, picks, tmp_path):
    picks.choose = [""]
    five_st.export_csv()
    assert list(tmp_path.iterdir()) == []


def test_exporting_an_empty_listing_says_there_is_nothing_to_export(window, picks, tmp_path):
    picks.choose = [str(tmp_path / "assets.csv")]
    window.export_csv()
    assert not (tmp_path / "assets.csv").exists()
    assert "nothing to export" in window.lbl_status.text()


# ---------------------------------------------------------------------------
# extracting
# ---------------------------------------------------------------------------
def wait_for_extraction(win, qapp) -> None:
    """Let the worker finish and its signals arrive."""
    assert win.worker is not None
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
    five_st.table.selectRow(0)
    picks.choose = [str(tmp_path)]
    five_st.extract_selected()
    wait_for_extraction(five_st, qapp)

    assert [path.name for path in tmp_path.iterdir()] == ["kuid 303030 10091.cdp"]


def test_extracting_with_nothing_selected_says_so(window, picks, tmp_path):
    picks.choose = [str(tmp_path)]
    window.extract_selected()
    assert window.worker is None
    assert "No asset is selected" in window.lbl_status.text()


def test_extracting_an_empty_listing_says_there_is_nothing(five_st, picks, tmp_path):
    five_st.close_all()
    picks.choose = [str(tmp_path)]
    five_st.extract_all()
    assert five_st.worker is None
    assert "nothing to extract" in five_st.lbl_status.text()


def test_a_cancelled_folder_dialog_starts_nothing(five_st, picks, tmp_path):
    picks.choose = [""]
    five_st.extract_all()
    assert five_st.worker is None
    assert list(tmp_path.iterdir()) == []


def test_an_asset_whose_pack_has_gone_away_is_reported(window, picks, qapp, tmp_path, said):
    """A pack listed a moment ago can be deleted before its assets are written."""
    copy = tmp_path / "copy.cdp"
    copy.write_bytes((SAMPLES / "5st.cdp").read_bytes())
    window.open_path(str(copy))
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
# settings, and what the window remembers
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
    dialog.policy.setCurrentIndex(dialog.policy.findData("skip"))
    the_ok_button(dialog).click()

    assert json.loads(kept.settings_file().read_text(encoding="utf-8")) == {
        "file_name_pattern": "$username_$build",
        "file_use_underscores": True,
        "file_use_kuid2": False,
        "file_save_policy": "skip",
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


def test_the_window_remembers_the_size_it_was_closed_at(qapp):
    win = CdpWindow()
    win.resize(640, 400)
    win.close()

    written = json.loads(kept.settings_file().read_text(encoding="utf-8"))
    assert written["window_width"] == 640
    assert written["window_height"] == 400

    again = CdpWindow()
    assert (again.width(), again.height()) == (640, 400)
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

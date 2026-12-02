"""Tests for the list of packs opened lately.

Nothing here needs a window: the list is kept by ``recent.py``, which is free of
Qt like ``chump.py``.  The GUI tests in ``test_gui.py`` cover the menu - that a
pack opened lands in it, that choosing a name opens it, and that a pack that has
gone is greyed out.

The list is always kept in a scratch folder, never in your settings.
"""

from __future__ import annotations

import json
from pathlib import Path

from cdpexplorer.paths import APP_NAME, config_dir
from cdpexplorer.recent import LIMIT, RecentFiles, recent_file
from cdpexplorer.settings import settings_file


def named(folder: Path, which: str) -> Path:
    """A file that exists, so nobody is blamed for a pack that is missing."""
    one = folder / which
    one.write_bytes(b"ACS$")
    return one


def store(tmp_path: Path, limit: int = LIMIT) -> RecentFiles:
    """A list kept in the scratch folder instead of your settings."""
    return RecentFiles(limit=limit, where=tmp_path / "recent.json")


# ---------------------------------------------------------------------------
# where the list is kept
# ---------------------------------------------------------------------------
def test_the_list_is_kept_in_the_programs_own_folder(tmp_path, monkeypatch):
    monkeypatch.setattr("cdpexplorer.recent.config_dir", lambda: tmp_path)
    assert recent_file() == tmp_path / "recent.json"


def test_it_sits_beside_the_settings_and_under_the_programs_name(tmp_path, monkeypatch):
    """One folder for everything the program keeps, so one place is one place.

    Each system reads its own folder out of its own variable - ``%APPDATA%`` on
    Windows, ``XDG_CONFIG_HOME`` elsewhere - so both are pointed at the scratch
    folder and the one this system ignores makes no difference to the answer.
    """
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert config_dir() == tmp_path / APP_NAME
    assert recent_file().parent == settings_file().parent


def test_the_folder_is_made_when_the_list_is_written(tmp_path):
    where = tmp_path / "deep" / "deeper" / "recent.json"
    RecentFiles(where=where).remember(named(tmp_path, "one.cdp"))
    assert where.is_file()


# ---------------------------------------------------------------------------
# what the list says, and in what order
# ---------------------------------------------------------------------------
def test_there_is_no_list_before_anything_has_been_opened(tmp_path):
    list_of = store(tmp_path)
    assert list_of.paths() == []
    assert len(list_of) == 0 and list(list_of) == []
    assert list_of.broken == "", "no file yet is an empty list, not a broken one"


def test_a_pack_opened_is_the_first_name_on_the_list(tmp_path):
    list_of = store(tmp_path)
    one = named(tmp_path, "one.cdp")
    list_of.remember(one)
    assert list_of.paths() == [one]


def test_the_last_pack_opened_is_the_first_name_on_the_list(tmp_path):
    list_of = store(tmp_path)
    first, second = named(tmp_path, "one.cdp"), named(tmp_path, "two.cmpa")
    list_of.remember(first)
    list_of.remember(second)
    assert list_of.paths() == [second, first]


def test_a_pack_opened_twice_is_named_once(tmp_path):
    """The list is a record of which packs, not of how often they were opened."""
    list_of = store(tmp_path)
    one = named(tmp_path, "one.cdp")
    other = named(tmp_path, "two.cdp")
    list_of.remember(one)
    list_of.remember(other)
    list_of.remember(one)
    assert list_of.paths() == [one, other]


def test_a_name_written_one_way_and_another_is_one_pack(tmp_path, monkeypatch):
    """The command line, a drag, the dialog and the menu do not spell a path alike."""
    one = named(tmp_path, "one.cdp")
    monkeypatch.chdir(tmp_path)
    list_of = store(tmp_path)
    list_of.remember(Path(one.name))
    list_of.remember(Path(".") / one.name)
    list_of.remember(Path(f"././{one.name}"))
    assert list_of.paths() == [one.resolve()]


def test_a_run_of_packs_lands_at_the_top_in_the_order_it_was_named(tmp_path):
    """Opening a folder of packs is one run: its packs, in order, above the rest."""
    list_of = store(tmp_path)
    older = named(tmp_path, "older.cdp")
    list_of.remember(older)
    run = [named(tmp_path, f"run{number}.cdp") for number in range(3)]
    list_of.remember_all(run)

    assert list_of.paths() == [*run, older]


def test_a_run_that_names_one_pack_twice_lists_it_once(tmp_path):
    list_of = store(tmp_path)
    first = named(tmp_path, "one.cdp")
    list_of.remember(first)
    second = named(tmp_path, "two.cdp")
    list_of.remember_all([second, first])
    assert list_of.paths() == [second, first]


def test_nothing_asked_for_writes_nothing(tmp_path):
    list_of = store(tmp_path)
    list_of.remember_all([])
    list_of.remember(None)
    assert list_of.paths() == []
    assert not (tmp_path / "recent.json").exists()


# ---------------------------------------------------------------------------
# how many names, and for how long
# ---------------------------------------------------------------------------
def test_only_the_ten_most_recent_openings_are_kept(tmp_path):
    opened = [named(tmp_path, f"pack{number}.cdp") for number in range(LIMIT + 3)]
    list_of = store(tmp_path)
    for one in opened:
        list_of.remember(one)

    assert list_of.paths() == list(reversed(opened[-LIMIT:]))
    assert len(list_of) == LIMIT


def test_a_list_read_back_holds_no_more_than_the_limit(tmp_path):
    """A list written by a more generous version is trimmed rather than shown."""
    where = tmp_path / "recent.json"
    too_many = [str(named(tmp_path, f"pack{number}.cdp")) for number in range(LIMIT + 4)]
    where.write_text(json.dumps(too_many), encoding="utf-8")
    assert len(RecentFiles(where=where)) == LIMIT


def test_clearing_the_list_forgets_every_name(tmp_path):
    list_of = store(tmp_path)
    list_of.remember(named(tmp_path, "one.cdp"))
    list_of.clear()
    assert list_of.paths() == []


def test_a_cleared_list_stays_cleared(tmp_path):
    """Forgetting is written down, so the next window starts empty too."""
    where = tmp_path / "recent.json"
    RecentFiles(where=where).remember(named(tmp_path, "one.cdp"))
    RecentFiles(where=where).clear()
    assert RecentFiles(where=where).paths() == []
    assert json.loads(where.read_text(encoding="utf-8")) == []


def test_the_list_is_written_as_it_goes_and_read_back_by_the_next_opening(tmp_path):
    where = tmp_path / "recent.json"
    one, other = named(tmp_path, "one.cdp"), named(tmp_path, "two.cmpa")
    RecentFiles(where=where).remember_all([one, other])
    assert RecentFiles(where=where).paths() == [one, other]


# ---------------------------------------------------------------------------
# when the list itself is no good
# ---------------------------------------------------------------------------
def test_a_list_that_is_not_written_as_a_list_is_said_and_done_without(tmp_path):
    where = tmp_path / "recent.json"
    where.write_text(json.dumps({"one.cdp": "yes"}), encoding="utf-8")
    list_of = RecentFiles(where=where)
    assert list_of.paths() == []
    assert "shape" in list_of.broken


def test_a_list_that_cannot_be_read_at_all_is_said_and_done_without(tmp_path):
    where = tmp_path / "recent.json"
    where.write_text("{ not json", encoding="utf-8")
    list_of = RecentFiles(where=where)
    assert list_of.paths() == []
    assert "could not read" in list_of.broken


def test_a_list_holding_something_odd_ignores_that_name_and_keeps_the_rest(tmp_path):
    where = tmp_path / "recent.json"
    one = named(tmp_path, "one.cdp")
    where.write_text(json.dumps([str(one), 7, "", None, {}]), encoding="utf-8")
    assert RecentFiles(where=where).paths() == [one]


def test_a_list_that_cannot_be_written_is_said_and_the_names_are_still_kept(tmp_path):
    """A list that will not go to disk is a lost convenience, nothing worse."""
    where = tmp_path / "recent.json"
    where.mkdir()  # a folder where the file should be: nothing can be written
    list_of = RecentFiles(where=where)
    one = named(tmp_path, "one.cdp")
    list_of.remember(one)

    assert list_of.paths() == [one], "this window still knows what it opened"
    assert "could not save" in list_of.broken
    assert RecentFiles(where=tmp_path / "other.json").paths() == []


def test_a_broken_list_is_fixed_by_the_next_write(tmp_path):
    where = tmp_path / "recent.json"
    where.write_text("{ not json", encoding="utf-8")
    list_of = RecentFiles(where=where)
    assert list_of.broken

    list_of.remember(named(tmp_path, "one.cdp"))
    assert list_of.broken == "" and list_of.paths()

"""Tests for cdpexplorer.settings: the JSON file the program keeps about itself.

Each test points the settings at a file of its own inside ``tmp_path``, so the
run never reads or writes the real ``%APPDATA%\\CDPExplorer``.

What matters here is that a settings file is a text file somebody can edit by
hand: a value of the wrong kind, a file that is not JSON at all, keys from a
newer build and a folder that cannot be written are all ordinary happenings,
and none of them is allowed to raise.
"""

from __future__ import annotations

import json

import pytest

from cdpexplorer.paths import APP_NAME, config_dir
from cdpexplorer.settings import DEFAULT_PATTERN, Settings, settings_file


@pytest.fixture
def where(tmp_path):
    """A settings file that does not exist yet, in a folder that does."""
    return tmp_path / "settings.json"


# ---------------------------------------------------------------------------
# where the file lives
# ---------------------------------------------------------------------------
def test_the_settings_file_is_settings_json_in_the_programs_own_folder():
    """The plan for this program asks for ``%APPDATA%\\CDPExplorer\\settings.json``."""
    assert settings_file() == config_dir() / "settings.json"
    assert APP_NAME in str(config_dir())


def test_the_folder_is_named_after_the_program_without_a_space():
    """A folder somebody has to type is spelled the way it is typed."""
    assert APP_NAME == "CDPExplorer"
    assert " " not in APP_NAME
    assert settings_file().name == "settings.json"


# ---------------------------------------------------------------------------
# reading one that is not there, or not sensible
# ---------------------------------------------------------------------------
def test_no_file_yet_is_an_empty_set_of_settings_with_no_complaint(where):
    settings = Settings(where)
    assert settings.broken == ""
    assert settings.get("anything") is None
    assert not where.exists(), "looking something up leaves nothing behind"


def test_every_known_setting_has_a_default(where):
    settings = Settings(where)
    assert settings.file_name_pattern == DEFAULT_PATTERN
    assert settings.use_underscores is False
    assert settings.use_kuid2 is False
    assert settings.config_as_text is False, "the tags are what the game reads back"
    assert settings.resolve_authors is False, "nothing is asked before anybody agrees"


def test_a_default_is_not_a_decision(where):
    """``remembers`` tells a settled setting from one only read off the defaults.

    The first run asks about the author names and writes the answer; a second run
    has nothing to ask, and it does not matter which way the answer went.
    """
    settings = Settings(where)
    assert not settings.remembers("resolve_authors")
    assert not settings.remembers("file_use_underscores")

    settings.resolve_authors = False
    assert settings.remembers("resolve_authors"), "a no is an answer like any other"
    assert Settings(where).remembers("resolve_authors")


def test_the_author_lookup_is_remembered_whichever_way_it_went(where):
    settings = Settings(where)
    settings.resolve_authors = True
    assert Settings(where).resolve_authors is True

    settings.resolve_authors = False
    assert Settings(where).resolve_authors is False


@pytest.mark.parametrize(
    "written",
    ["", "this is not json", "[1, 2, 3]", '"just a word"', "5"],
    ids=["empty", "not json", "a list", "a string", "a number"],
)
def test_a_file_that_is_not_a_set_of_settings_says_so_and_carries_on(where, written):
    where.write_text(written, encoding="utf-8")
    settings = Settings(where)
    assert settings.broken, "the window shows this, so it has to say something"
    assert settings.file_name_pattern == DEFAULT_PATTERN, "the defaults still work"


def test_something_else_in_the_way_of_the_file_is_read_as_no_settings(where):
    """A folder called settings.json is not a settings file, and not a problem."""
    where.mkdir()
    settings = Settings(where)
    assert settings.broken == ""
    assert settings.file_name_pattern == DEFAULT_PATTERN


def test_a_file_that_cannot_be_written_says_why(where):
    blocked = where.parent / "blocked.json"
    (where.parent / "not a folder").write_text("in the way", encoding="utf-8")
    unwritable = where.parent / "not a folder" / "settings.json"
    settings = Settings(unwritable)
    assert settings.broken == ""
    settings.use_underscores = True
    assert settings.broken, "a settings change that could not be saved has to be reported"
    assert not blocked.exists()


# ---------------------------------------------------------------------------
# writing
# ---------------------------------------------------------------------------
def test_a_change_is_written_and_read_back_by_a_later_window(where):
    Settings(where).use_underscores = True
    assert Settings(where).use_underscores is True
    assert json.loads(where.read_text(encoding="utf-8"))["file_use_underscores"] is True


def test_a_folder_that_is_not_there_is_made_on_the_way(where):
    deep = where.parent / "deep" / "down" / "settings.json"
    Settings(deep).use_underscores = True
    assert deep.is_file()


def test_the_file_is_read_as_json_by_a_person(where):
    settings = Settings(where)
    settings.file_name_pattern = "$username ($kuid)"
    settings.use_kuid2 = True
    settings.config_as_text = True
    written = json.loads(where.read_text(encoding="utf-8"))
    assert written["file_name_pattern"] == "$username ($kuid)"
    assert written["file_use_kuid2"] is True
    assert written["unpack_config_text"] is True
    assert set(written) <= {
        "file_name_pattern",
        "file_use_underscores",
        "file_use_kuid2",
        "unpack_config_text",
        "resolve_authors",
        "window_width",
        "window_height",
        "window_maximized",
    }


def test_keys_from_a_newer_build_survive_a_write(where):
    """A settings file written by a newer build still says what it said."""
    where.write_text(
        json.dumps({"file_use_underscores": True, "a_setting_from_the_future": 7}),
        encoding="utf-8",
    )
    settings = Settings(where)
    settings.use_kuid2 = True
    written = json.loads(where.read_text(encoding="utf-8"))
    assert written["a_setting_from_the_future"] == 7
    assert written["file_use_kuid2"] is True


def test_a_key_this_build_no_longer_uses_is_left_where_it_is(where):
    """An old settings file keeps its key; nothing is quietly rewritten.

    ``file_save_policy`` was taken out of this program - the window now asks
    about a file that is already there instead of remembering an answer - and a
    person who had set it once should find the file unchanged rather than
    tidied, with the key simply doing nothing.
    """
    where.write_text(
        json.dumps({"file_save_policy": "skip", "file_use_underscores": True}), encoding="utf-8"
    )

    settings = Settings(where)
    settings.use_kuid2 = True

    written = json.loads(where.read_text(encoding="utf-8"))
    assert written["file_save_policy"] == "skip", "the old key stands, unused"
    assert written["file_use_kuid2"] is True


def test_saving_the_same_value_writes_nothing_new(where):
    settings = Settings(where)
    settings.use_kuid2 = True
    before = where.stat().st_mtime_ns
    settings.use_kuid2 = True
    assert where.stat().st_mtime_ns == before


# ---------------------------------------------------------------------------
# values of the wrong kind
# ---------------------------------------------------------------------------
def test_a_value_of_the_wrong_kind_counts_as_nothing_remembered(where):
    where.write_text(
        json.dumps({"file_use_underscores": "yes please", "window_width": "wide"}),
        encoding="utf-8",
    )
    settings = Settings(where)
    assert settings.use_underscores is False
    assert settings.get("window_width", 0, as_=int) == 0


def test_a_number_is_not_a_yes(where):
    """``1`` in a file somebody edited is not taken for ``True``."""
    where.write_text(json.dumps({"file_use_kuid2": 1}), encoding="utf-8")
    assert Settings(where).use_kuid2 is False


def test_the_caller_always_gets_an_answer(where):
    assert Settings(where).get("window_width", 640) == 0  # the default wins
    assert Settings(where).get("no such setting", "fallback") == "fallback"


def test_a_window_left_maximized_is_remembered_that_way(where):
    settings = Settings(where)
    assert settings.get("window_maximized", as_=bool) is False  # nothing said yet

    settings.set("window_maximized", True)

    assert json.loads(where.read_text(encoding="utf-8"))["window_maximized"] is True
    assert Settings(where).get("window_maximized", as_=bool) is True


def test_a_window_maximized_written_as_text_is_nothing_remembered(where):
    where.write_text(json.dumps({"window_maximized": "sure"}), encoding="utf-8")
    assert Settings(where).get("window_maximized", as_=bool) is False


# ---------------------------------------------------------------------------
# the name pattern, which the window's dialog fills in
# ---------------------------------------------------------------------------
def test_a_pattern_round_trips(where):
    settings = Settings(where)
    settings.file_name_pattern = "$kuid_$username"
    assert settings.file_name_pattern == "$kuid_$username"
    assert json.loads(where.read_text(encoding="utf-8"))["file_name_pattern"] == "$kuid_$username"


def test_a_pattern_of_nothing_at_all_is_not_a_name(where):
    """A blank pattern would put an asset's file in one called ".cdp"."""
    settings = Settings(where)
    settings.file_name_pattern = ""
    assert settings.file_name_pattern == DEFAULT_PATTERN
    settings.file_name_pattern = "   "
    assert settings.file_name_pattern == DEFAULT_PATTERN


def test_a_settings_file_full_of_nonsense_still_names_by_the_kuid(where):
    where.write_text(json.dumps({"file_name_pattern": 4}), encoding="utf-8")
    assert Settings(where).file_name_pattern == DEFAULT_PATTERN

"""Tests for cdpexplorer.asset: one asset of a listing, and the row it makes.

An asset is mostly a bag of tags, so what is worth testing is what the bag
decides on its own: how a build tag of any shape becomes the one decimal the
listing shows, what the defaults are when a tag is missing, and that a row is
always the same ten columns in the same order.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from cdpexplorer.asset import (
    COLUMNS,
    DEFAULT_TRAINS_BUILD,
    GRID_COLUMNS,
    Asset,
    COL_AUTHOR,
    COL_BUILD,
    COL_FILENAME,
    COL_KIND,
    COL_KUID,
    COL_USERNAME,
)
from cdpexplorer.kuid import Kuid


def an_asset(**changes) -> Asset:
    """An asset with these fields changed from what a bare one holds."""
    asset = Asset(kuid=Kuid("<kuid:474195:10010>"), source=Path("somewhere.cdp"))
    for name, value in changes.items():
        setattr(asset, name, value)
    return asset


# ---------------------------------------------------------------------------
# the build number
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "written,shown",
    [
        (1.3, "1.3"),
        (1.5, "1.5"),
        (1, "1.0"),
        ("1.3", "1.3"),
        ("2", "2.0"),
        (" 1.9 ", "1.9"),
        ("1.2.3", "1.2"),
        ("no number", "0.0"),
        ("", "0.0"),
    ],
)
def test_a_build_tag_of_any_shape_shows_one_decimal(written, shown):
    asset = an_asset()
    asset.set_trainz_build(written)
    assert asset.trainz_build_text == shown


def test_an_asset_that_never_said_which_build_is_the_default():
    """Trainz assumes 1.3, so a listing says that rather than nothing."""
    assert an_asset().trainz_build == DEFAULT_TRAINS_BUILD
    assert an_asset().trainz_build_text == "1.3"


def test_a_build_of_zero_is_kept_as_zero():
    """A bogus build tag is not the same as a missing one: 0.0 stays 0.0."""
    asset = an_asset()
    asset.set_trainz_build("no number")
    assert asset.trainz_build == 0.0


# ---------------------------------------------------------------------------
# the row a listing is built from
# ---------------------------------------------------------------------------
def test_a_row_is_the_columns_in_order():
    asset = an_asset(
        username="a signal box",
        kind="scenery",
        category_class="BH",
        category_region="SU",
        category_era="1950s",
        description="beside the platform",
    )
    assert asset.row() == [
        "<kuid:474195:10010>",
        "a signal box",
        "#474195",
        "scenery",
        "BH",
        "1.3",
        "SU",
        "1950s",
        "beside the platform",
        "somewhere.cdp",
    ]
    assert len(COLUMNS) == len(asset.row())


@pytest.mark.parametrize(
    "text,author",
    [
        ("<kuid:474195:10010>", "#474195"),
        ("<kuid2:132952:131304:10>", "#132952"),
    ],
)
def test_the_author_is_the_user_id_half_of_the_kuid(text, author):
    """Two assets by the same maker share the column, whatever their kuids say."""
    asset = an_asset(kuid=Kuid(text))
    assert asset.author_text == author
    assert asset.row()[COL_AUTHOR] == author


@pytest.mark.parametrize(
    "text,author",
    [
        ("<kuid:0:100503>", "-"),
        ("<kuid:-2:100503>", "unknown"),
        ("<kuid:-1:100503>", "Auran"),
        ("<kuid:16777400:123456>", "Auran"),
        ("<kuid2:0:100503:0>", "-"),
    ],
)
def test_an_author_id_that_is_not_an_account_has_a_name_of_its_own(text, author):
    """Nobody, an unknown maker and the built-in assets are settled, not asked."""
    asset = an_asset(kuid=Kuid(text))
    assert asset.author_text == author
    assert asset.row()[COL_AUTHOR] == author


def test_the_author_column_sits_between_the_username_and_the_kind():
    """Who made the asset is asked next to what it is called, not among its tags."""
    assert COLUMNS[1:4] == ("Username", "Author", "Kind")
    assert COL_AUTHOR == COL_USERNAME + 1
    assert COL_KIND == COL_AUTHOR + 1


def test_the_grid_shows_the_author_too():
    """The grid drops Filename and keeps everything else, Author included."""
    row = an_asset().grid_row()
    assert len(row) == len(GRID_COLUMNS)
    assert row[COL_AUTHOR] == "#474195"


def test_an_account_name_takes_the_place_of_the_author_number():
    """A name is what the column is for; the number is what is left without one."""
    asset = an_asset(kuid=Kuid("<kuid:474195:10010>"))
    asset.author_name = "VVMM"
    assert asset.author_text == "VVMM"
    assert asset.row()[COL_AUTHOR] == "VVMM"
    assert asset.kuid_text == "<kuid:474195:10010>", "the kuid keeps its own number"


def test_a_name_of_nothing_leaves_the_number_it_was_read_as():
    asset = an_asset()
    assert asset.author_name == ""
    assert asset.author_text == "#474195"


def test_the_kuid_column_shows_whichever_spelling_the_kuid_would_use():
    asset = an_asset(kuid=Kuid("<kuid:16777400:123456>"))
    assert asset.row()[COL_KUID] == "<kuid2:-16777032:123456:0>"
    assert asset.kuid_text == "<kuid2:-16777032:123456:0>"


def test_the_filename_column_is_the_pack_the_asset_came_out_of():
    source = Path("D:") / "downloads" / "consist.cdp"
    asset = an_asset(source=source)
    assert asset.row()[COL_FILENAME] == str(source)


def test_a_bare_asset_is_still_a_whole_row():
    """An asset with no tags at all still fills every column with something."""
    asset = Asset()
    row = asset.row()
    assert len(row) == len(COLUMNS)
    assert row[COL_KUID] == "<kuid:0:0>"
    assert row[COL_BUILD] == "1.3"
    assert all(isinstance(value, str) for value in row)


def test_two_copies_that_agree_say_the_same_about_themselves():
    """Reading one asset out of two packs changes nothing about what it says."""
    first = an_asset(username="Al_trava_1", kind="scenery", source=Path("first.cdp"))
    second = an_asset(username="Al_trava_1", kind="scenery", source=Path("second.cdp"))
    assert first.what_it_says() == second.what_it_says()


@pytest.mark.parametrize(
    "field,value",
    [
        ("username", "another name"),
        ("kind", "train"),
        ("category_class", "locomotive"),
        ("trainz_build", 3.6),
        ("category_region", "Australia"),
        ("category_era", "1960s"),
        ("description", "something else"),
    ],
)
def test_a_column_saying_something_else_makes_two_copies_different(field, value):
    """Every tag the listing reads is compared, not just some of them."""
    assert an_asset(**{field: value}).what_it_says() != an_asset().what_it_says()


def test_the_kuid_the_author_and_the_pack_are_left_out_of_what_an_asset_says():
    """The kuid is how the copies are found; the author is that kuid's user id.

    Two packs holding one kuid is the question being asked, not an answer to
    it, and the author column is the user id half of the kuid with a name over
    it, so it agrees whatever a lookup has found for one copy or the other.
    """
    plain = an_asset()
    other = an_asset(
        kuid=Kuid("<kuid:16777215:999>"),
        author_name="VVMM",
        source=Path("elsewhere.cdp"),
    )
    assert plain.what_it_says() == other.what_it_says()

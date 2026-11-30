"""Tests for cdpexplorer.asset: one asset of a listing, and the row it makes.

An asset is mostly a bag of tags, so what is worth testing is what the bag
decides on its own: how a build tag of any shape becomes the one decimal the
listing shows, what the defaults are when a tag is missing, and that a row is
always the same nine columns in the same order.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from cdpexplorer.asset import (
    COLUMNS,
    DEFAULT_TRAINS_BUILD,
    Asset,
    COL_BUILD,
    COL_FILENAME,
    COL_KUID,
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
        "scenery",
        "BH",
        "1.3",
        "SU",
        "1950s",
        "beside the platform",
        "somewhere.cdp",
    ]
    assert len(COLUMNS) == len(asset.row())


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

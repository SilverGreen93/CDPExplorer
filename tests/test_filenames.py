"""Tests for cdpexplorer.filenames: the file name an extracted asset gets.

The old program named an extracted asset from up to three of its details, in an
order set in a dialog, joined with spaces or underscores.  The same choices are
tested here whatever they arrive as - a :class:`NameStyle` from the command line
or a settings file from the window - because both have to produce the same name
for the same asset.

Nothing here touches a disk: the name is a ``Path`` that is never opened, so the
interesting part is what the name is made of and what a file system would refuse.
"""

from __future__ import annotations

import pytest

from cdpexplorer.asset import Asset
from cdpexplorer.filenames import NameStyle, export_name, safe_name
from cdpexplorer.kuid import Kuid
from cdpexplorer.settings import PART_NONE, Settings


def an_asset(username: str = "wozek lxd2 268", build="1.5", kuid="<kuid:393457:13>") -> Asset:
    asset = Asset(kuid=Kuid(kuid), username=username, source="somewhere.cdp")
    asset.set_trainz_build(build)
    return asset


def name_of(asset: Asset, style: NameStyle, base="out") -> str:
    """The file name, without the ``.cdp`` the save step adds."""
    return export_name(asset, base, style).name


# ---------------------------------------------------------------------------
# the parts, in the order they were asked for
# ---------------------------------------------------------------------------
def test_the_default_is_the_kuid_alone():
    assert name_of(an_asset(), NameStyle()) == "kuid 393457 13"


def test_the_parts_go_in_the_order_they_are_listed():
    style = NameStyle(["username", "KUID"])
    assert name_of(an_asset(), style) == "wozek lxd2 268 kuid 393457 13"

    style = NameStyle(["KUID", "username"])
    assert name_of(an_asset(), style) == "kuid 393457 13 wozek lxd2 268"


def test_the_build_is_written_with_one_decimal():
    style = NameStyle(["KUID", "build"])
    assert name_of(an_asset(build=2), style) == "kuid 393457 13 2.0"


def test_a_blank_part_adds_nothing():
    style = NameStyle(["username", PART_NONE, "build"])
    assert name_of(an_asset(), style) == "wozek lxd2 268 1.5"


def test_underscores_join_what_spaces_would_otherwise():
    spaced = NameStyle(["username", "KUID"])
    joined = NameStyle(["username", "KUID"], use_underscores=True)
    assert name_of(an_asset(), spaced) == "wozek lxd2 268 kuid 393457 13"
    assert name_of(an_asset(), joined) == "wozek_lxd2_268_kuid_393457_13"


def test_the_kuid2_form_carries_the_version():
    plain = NameStyle(["KUID"])
    kuid2 = NameStyle(["KUID"], use_kuid2=True)
    assert name_of(an_asset(), plain) == "kuid 393457 13"
    assert name_of(an_asset(), kuid2) == "kuid2 393457 13 0"

    # a version only shows up in the short form when the kuid has to be written
    # as kuid2 anyway
    assert name_of(an_asset(kuid="<kuid2:16777032:123456:13>"), plain) == "kuid2 16777032 123456 13"


def test_a_negative_user_id_never_names_itself_kuid2():
    """The version of a negative user id is only its sign, so it is left out."""
    asset = an_asset(kuid="<kuid:-12468239:123>")
    assert name_of(asset, NameStyle(["KUID"], use_kuid2=True)) == "kuid -12468239 123"
    # the same asset read the way the game writes it, with the user id run over
    # out of its bits, names itself the same way
    assert name_of(an_asset(kuid="<kuid:16777400:123456>"), NameStyle(["KUID"], use_kuid2=True)) == (
        "kuid -16777032 123456"
    )


def test_a_name_is_still_safe_when_the_kuid_has_to_be_written_the_long_way():
    """A user id that ran over into the version bits keeps its own file name."""
    asset = an_asset(kuid="<kuid:16777400:123456>")
    assert name_of(asset, NameStyle(["KUID"])) == "kuid2 -16777032 123456 0"


# ---------------------------------------------------------------------------
# what a file system would refuse
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "username",
    [
        'a<b>c',
        'a"quoted" name',
        "a/path\\name",
        "a|pipe|name",
        "what? about *this*",
        "control\x01characters",
        "  leading and trailing  ",
        "a name ending in a dot.",
    ],
)
def test_a_name_a_file_system_would_refuse_is_cleaned_rather_than_dropped(username):
    asset = an_asset(username=username)
    name = name_of(asset, NameStyle(["username", "KUID"]))
    assert name, "cleaning never empties a name"
    for refused in '<>:"/\\|?*':
        assert refused not in name, username
    assert not name.endswith((" ", ".")), username
    assert "kuid 393457 13" in name


def test_a_username_of_nothing_at_all_leaves_the_other_parts_alone():
    assert name_of(an_asset(username=""), NameStyle(["username", "KUID"])) == "kuid 393457 13"


def test_a_name_of_nothing_at_all_falls_back_to_the_kuid():
    """An untitled asset with only untitled parts still gets a name."""
    asset = an_asset(username="")
    assert name_of(asset, NameStyle(["username"])) == "kuid2 393457 13 0"
    # and the fallback is the short form when the user id is negative
    asset = an_asset(username="", kuid="<kuid:-12468239:123>")
    assert name_of(asset, NameStyle(["username"])) == "kuid -12468239 123"


# ---------------------------------------------------------------------------
# a style that cannot produce a name is corrected
# ---------------------------------------------------------------------------
def test_a_style_of_no_parts_at_all_names_by_the_kuid():
    assert name_of(an_asset(), NameStyle(parts=[])) == "kuid 393457 13"
    assert name_of(an_asset(), NameStyle(parts=[PART_NONE, PART_NONE])) == "kuid 393457 13"


def test_normalizing_keeps_the_other_choices():
    style = NameStyle(parts=[PART_NONE], use_underscores=True, use_kuid2=True)
    assert style.normalized().parts == ["KUID"]
    assert style.normalized().use_underscores
    assert style.normalized().use_kuid2
    assert name_of(an_asset(), style) == "kuid2_393457_13_0"


def test_the_underscores_apply_to_the_whole_name_not_just_the_joins():
    """A space inside a username becomes an underscore too, so the name is one word."""
    style = NameStyle(["username", "KUID"], use_underscores=True)
    assert "_" in name_of(an_asset(username="two words"), style)
    assert " " not in name_of(an_asset(username="two words"), style)


# ---------------------------------------------------------------------------
# a pattern: text with $kuid, $username and $build written into it
# ---------------------------------------------------------------------------
def test_a_pattern_fills_its_placeholders_and_keeps_the_rest():
    assert name_of(an_asset(), NameStyle(pattern="$kuid")) == "kuid 393457 13"
    assert (
        name_of(an_asset(), NameStyle(pattern="$kuid_$username"))
        == "kuid 393457 13_wozek lxd2 268"
    )
    assert name_of(an_asset(), NameStyle(pattern="$build - $username")) == "1.5 - wozek lxd2 268"


def test_a_placeholder_written_in_the_wrong_case_is_ordinary_text():
    """Only the spelled-out words mean anything; the rest stands as typed."""
    assert name_of(an_asset(), NameStyle(pattern="$KUID $kuid")) == "$KUID kuid 393457 13"
    assert name_of(an_asset(), NameStyle(pattern="kuid")) == "kuid"
    assert name_of(an_asset(), NameStyle(pattern="cost $50")) == "cost $50"


def test_the_kuid2_choice_is_what_kuid_means_in_a_pattern():
    plain = NameStyle(pattern="$kuid")
    kuid2 = NameStyle(pattern="$kuid", use_kuid2=True)
    assert name_of(an_asset(), plain) == "kuid 393457 13"
    assert name_of(an_asset(), kuid2) == "kuid2 393457 13 0"
    # a negative user id is spelled short in a pattern too
    asset = an_asset(kuid="<kuid:-12468239:123>")
    assert name_of(asset, kuid2) == "kuid -12468239 123"


def test_a_pattern_of_text_only_names_every_asset_the_same():
    """Not our problem: the collision policy is what tells two assets apart."""
    assert name_of(an_asset(), NameStyle(pattern="every asset")) == "every asset"


def test_a_pattern_whose_placeholders_come_to_nothing_falls_back_to_the_kuid():
    asset = an_asset(username="")
    assert name_of(asset, NameStyle(pattern="$username")) == "kuid2 393457 13 0"


def test_a_pattern_taking_the_underscores_tick():
    style = NameStyle(pattern="$username ($kuid)", use_underscores=True)
    assert name_of(an_asset(username="two words"), style) == "two_words_(kuid_393457_13)"


def test_a_pattern_writes_nothing_a_file_system_would_refuse():
    asset = an_asset(username='what/about "this"?')
    name = name_of(asset, NameStyle(pattern="[$username] $kuid"))
    for refused in '<>:"/\\|?*':
        assert refused not in name
    assert "kuid 393457 13" in name


def test_a_pattern_of_spaces_at_all_names_by_the_kuid():
    assert name_of(an_asset(), NameStyle(pattern="   ")) == "kuid 393457 13"


# ---------------------------------------------------------------------------
# the settings, which the window edits, say the same thing
# ---------------------------------------------------------------------------
def test_a_name_style_reads_the_settings(tmp_path):
    settings = Settings(tmp_path / "settings.json")
    settings.file_name_pattern = "$build $kuid"
    settings.use_underscores = True
    settings.use_kuid2 = True

    style = NameStyle.from_settings(settings)
    assert name_of(an_asset(), style) == "1.5_kuid2_393457_13_0"


def test_the_settings_and_a_switch_written_out_by_hand_agree(tmp_path):
    """The GUI and the command line name the same asset the same way."""
    settings = Settings(tmp_path / "settings.json")
    settings.file_name_pattern = "$username $kuid"

    from_the_window = name_of(an_asset(), NameStyle.from_settings(settings))
    from_the_command_line = name_of(an_asset(), NameStyle(["username", "KUID"]))
    assert from_the_window == from_the_command_line


def test_the_base_folder_is_kept(tmp_path):
    asset = an_asset()
    assert export_name(asset, tmp_path / "out", NameStyle()).parent == tmp_path / "out"


# ---------------------------------------------------------------------------
# the cleaning on its own
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "given,wanted",
    [
        ("plain", "plain"),
        ("a b", "a b"),
        ('a"b', "a b"),
        ("a/../b", "a .. b"),
        ("padded   ", "padded"),
        ("ends with a dot.", "ends with a dot"),
        ("ends with a dot... ", "ends with a dot"),
        ("\x00\x01", ""),
        ("...", ""),
    ],
)
def test_safe_name_says_exactly_what_is_left(given, wanted):
    assert safe_name(given) == wanted


def test_a_name_only_of_illegal_characters_is_not_a_name_at_all():
    assert safe_name('<>:"/\\|?*') == ""

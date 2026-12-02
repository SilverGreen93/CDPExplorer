"""Tests for cdpexplorer.kuid: the eight bytes a kuid is, and the spellings of it.

The expectations are the ones the old Visual Basic version asserted in its own
``DebugKuid`` routine, so a conversion the old program got right still counts
as right here.  They are awkward on purpose: a user id only has 25 bits of its
own - 24 of number and a sign - and anything bigger spills into the version
bits that share the same four bytes, which is how ``<kuid:16777400:123456>``
turns into ``<kuid2:-16777032:123456:0>``.

A kuid is the bytes, so two spellings of the same asset are the same kuid: the
text is a way of saying it, not the thing itself.
"""

from __future__ import annotations

import pytest

from cdpexplorer.kuid import KUID_BYTES, Kuid

#: ``DebugKuid``: bytes in, text out
HEX_TO_TEXT = [
    ("01 00 00 01 40 E2 01 00", "<kuid2:-16777215:123456:0>"),
    ("01 00 00 FF 40 E2 01 00", "<kuid:-16777215:123456>"),
    ("01 00 00 01 0A B1 21 00", "<kuid2:-16777215:2208010:0>"),
    ("B8 00 00 FF 40 E2 01 00", "<kuid:-16777032:123456>"),
    ("B8 00 00 01 40 E2 01 00", "<kuid2:-16777032:123456:0>"),
    ("48 FF FF FE 40 E2 01 00", "<kuid2:16777032:123456:127>"),
]

#: ``DebugKuid``: text in, bytes out
TEXT_TO_HEX = [
    ("<kuid:16777400:123456>", "B8 00 00 01 40 E2 01 00"),
    ("<kuid2:-16777215:2208010:0>", "01 00 00 01 0A B1 21 00"),
    ("<kuid:-16777032:123456>", "B8 00 00 FF 40 E2 01 00"),
    ("<kuid:-16777400:123456>", "48 FF FF FE 40 E2 01 00"),
    ("<kuid2:16777032:123456:127>", "48 FF FF FE 40 E2 01 00"),
]

#: ``DebugKuid``: text in, the one-byte folder hash out
HASHES = [
    ("<kuid:-1:100503>", 0x1E),
    ("<kuid:-25:581>", 0x5F),
    ("<kuid:276266:100101>", 0x9A),
    ("<kuid2:132952:131304:10>", 0xB7),
    ("<kuid2:16777032:123456:127>", 0xEB),
    ("<kuid2:16777032:123456:13>", 0xEB),
]


# ---------------------------------------------------------------------------
# the conversions the old program checked
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("hex_kuid,text", HEX_TO_TEXT)
def test_bytes_read_as_the_text_the_game_would_write(hex_kuid, text):
    kuid = Kuid()
    assert kuid.set_kuid_from_hex(hex_kuid)
    assert kuid.as_string() == text


@pytest.mark.parametrize("text,hex_kuid", TEXT_TO_HEX)
def test_text_read_as_the_bytes_a_file_holds(text, hex_kuid):
    assert Kuid(text).hex_string == hex_kuid


@pytest.mark.parametrize("text,expected_hash", HASHES)
def test_the_folder_hash_is_the_one_the_game_sorts_by(text, expected_hash):
    assert Kuid(text).kuid_hash == expected_hash


def test_the_hash_ignores_the_version_of_a_positive_user_id():
    """An updated asset stays in the same folder, which is the whole point."""
    assert Kuid("<kuid2:16777032:123456:127>").kuid_hash == Kuid("<kuid2:16777032:123456:13>").kuid_hash


def test_a_kuid_written_short_keeps_its_parts():
    """``DebugKuid`` read the three parts of these back one at a time."""
    kuid = Kuid("<kuid:-25:581>")
    assert (kuid.user_id, kuid.content_id, kuid.version) == (-25, 581, 127)

    kuid = Kuid("<kuid2:16777032:123456:13>")
    assert (kuid.user_id, kuid.content_id, kuid.version) == (16777032, 123456, 13)


def test_a_version_is_written_into_the_bits_it_owns_and_read_back():
    kuid = Kuid("<kuid:-1:100503>")
    assert kuid.set_version(50)
    assert kuid.version == 50
    # the user id's sign bit is not the version's to change
    assert kuid.user_id == -1
    assert kuid.as_string() == "<kuid:-1:100503>"


@pytest.mark.parametrize("version", [-1, 128, 999])
def test_a_version_that_does_not_fit_is_refused(version):
    kuid = Kuid("<kuid:474195:10010>")
    before = kuid.kuid_bytes
    assert not kuid.set_version(version)
    assert kuid.kuid_bytes == before, "a refused version changes nothing"


# ---------------------------------------------------------------------------
# how the two spellings are chosen
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,as_string,as_kuid2",
    [
        ("<kuid:474195:10010>", "<kuid:474195:10010>", "<kuid2:474195:10010:0>"),
        ("<kuid2:132952:131304:10>", "<kuid2:132952:131304:10>", "<kuid2:132952:131304:10>"),
        # a kuid2 spelled without a version is the old way of writing a version
        # of 127, not of 0
        ("<kuid2:146087:27023>", "<kuid2:146087:27023:127>", "<kuid2:146087:27023:127>"),
        # a negative user id has no version to add: the 127 above it is only the
        # sign, so asking for the long form says the short form after all
        ("<kuid:-1:100503>", "<kuid:-1:100503>", "<kuid:-1:100503>"),
        ("<kuid:-25:581>", "<kuid:-25:581>", "<kuid:-25:581>"),
        ("<kuid:16777400:123456>", "<kuid2:-16777032:123456:0>", "<kuid:-16777032:123456>"),
    ],
)
def test_the_long_spelling_stands_down_for_a_negative_user_id(text, as_string, as_kuid2):
    kuid = Kuid(text)
    assert kuid.as_string() == as_string
    assert kuid.as_kuid2_string() == as_kuid2
    assert str(kuid) == as_string
    assert repr(kuid) == f"Kuid({as_string!r})"


@pytest.mark.parametrize(
    "text,expected",
    [
        ("<kuid:474195:10010>", "<kuid:474195:10010>"),
        ("<kuid2:132952:131304:10>", "<kuid:132952:131304>"),
        ("<kuid:16777400:123456>", "<kuid:-16777032:123456>"),
    ],
)
def test_the_short_spelling_ignores_the_version(text, expected):
    assert Kuid(text).as_kuid_string() == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("<kuid:123:1234>", "<kuid:123:1234>"),
        ("<kuid2:123:1234:2>", "<kuid:123:1234>"),
        ("<kuid2:333:444:6>", "<kuid:333:444>"),
        ("<kuid:333:444:127>", "<kuid:333:444>"),
        ("<kuid:16777400:123456>", "<kuid:-16777032:123456>"),
    ],
)
def test_the_class_spelling_names_the_asset_and_not_its_version(text, expected):
    """User id and content id alone: the asset, however many builds of it."""
    assert Kuid(text).as_class_string() == expected


def test_two_versions_of_one_asset_share_one_class():
    assert Kuid("<kuid:123:1234>").as_class_string() == Kuid("<kuid2:123:1234:2>").as_class_string()
    assert Kuid("<kuid:123:1234>").as_class_string() != Kuid("<kuid:123:1235>").as_class_string()


@pytest.mark.parametrize("text", ["<kuid:224567:2943774475>", "<kuid:224567:-1351192821>"])
def test_a_content_id_over_2_31_is_the_negative_one_it_wraps_to(text):
    """The game writes big content ids unsigned; a signed int32 reads them back."""
    assert Kuid(text).as_string() == "<kuid:224567:-1351192821>"


def test_the_parts_can_be_given_directly():
    by_parts = Kuid(user_id=474195, content_id=10010)
    assert by_parts.as_string() == "<kuid:474195:10010>"
    assert Kuid("<kuid:474195:10010>") == by_parts

    with_version = Kuid(user_id=474195, content_id=10010, version=7)
    assert with_version.as_string() == "<kuid2:474195:10010:7>"


# ---------------------------------------------------------------------------
# the bytes themselves
# ---------------------------------------------------------------------------
def test_equality_is_the_bytes_and_not_the_spelling():
    """One asset, said two ways, is one asset."""
    assert Kuid("<kuid:16777400:123456>") == Kuid("<kuid2:-16777032:123456:0>")
    assert hash(Kuid("<kuid:16777400:123456>")) == hash(Kuid("<kuid2:-16777032:123456:0>"))
    assert len({Kuid("<kuid:16777400:123456>"), Kuid("<kuid2:-16777032:123456:0>")}) == 1
    assert Kuid("<kuid:1:2>") != Kuid("<kuid:1:3>")
    assert Kuid("<kuid:1:2>") != "<kuid:1:2>"


def test_an_empty_kuid_is_the_null_kuid():
    assert Kuid().kuid_bytes == b"\x00" * KUID_BYTES
    assert Kuid().as_string() == "<kuid:0:0>"


def test_the_bytes_come_from_a_file_in_order_and_only_the_first_eight():
    assert Kuid(b"\x53\x3c\x07\x00\xe9\x86\x01\x00").hex_string == "53 3C 07 00 E9 86 01 00"
    assert Kuid(b"\x53\x3c\x07\x00\xe9\x86\x01\x00\x00\x00").kuid_bytes == bytes.fromhex("533c0700e9860100")
    assert not Kuid().set_kuid(b"\x53\x3c"), "seven bytes are not a kuid"


def test_the_hex_form_takes_any_of_the_separators_the_old_tool_took():
    for spelled in ["53 3C 07 00 E9 86 01 00", "53-3C-07-00-E9-86-01-00", "53:3C:07:00:E9:86:01:00", "53,3C,07,00,E9,86,01,00"]:
        kuid = Kuid()
        assert kuid.set_kuid_from_hex(spelled), spelled
        assert kuid.hex_string == "53 3C 07 00 E9 86 01 00"
        assert kuid.user_id == 474195 and kuid.content_id == 100073 and kuid.version == 0


@pytest.mark.parametrize("spelled", ["", "474195", "kuid", "one two three"])
def test_text_that_is_not_a_kuid_leaves_the_old_one_alone(spelled):
    """A container named something odd should not blank an asset's identity."""
    kuid = Kuid("<kuid:474195:10010>")
    assert not kuid.set_kuid(spelled)
    assert kuid.as_string() == "<kuid:474195:10010>"


@pytest.mark.parametrize("spelled", ["", "53 3C 07", "zz zz zz zz zz zz zz zz"])
def test_hex_that_is_not_eight_bytes_is_refused(spelled):
    kuid = Kuid("<kuid:474195:10010>")
    assert not kuid.set_kuid_from_hex(spelled)
    assert kuid.hex_string == "53 3C 07 00 1A 27 00 00"


def test_a_kuid_without_its_keyword_still_counts():
    """A CDP's asset containers are named ``kuid:474195:10010``, brackets and all or none."""
    for spelled in ["kuid:474195:10010", "<kuid:474195:10010>", "474195:10010", "<474195:10010>"]:
        kuid = Kuid(spelled)
        assert kuid.user_id == 474195, spelled
        assert kuid.content_id == 10010, spelled
    assert not Kuid().set_kuid("474195"), "one number alone is not a kuid"


def test_map_and_session_files_want_the_two_halves_the_other_way_round():
    kuid = Kuid("<kuid:474195:10010>")
    assert kuid.reversed_bytes == kuid.kuid_bytes[4:8] + kuid.kuid_bytes[0:4]
    assert kuid.reversed_hex_string == "1A 27 00 00 53 3C 07 00"


def test_something_that_is_neither_bytes_nor_text_is_not_a_kuid():
    with pytest.raises(TypeError):
        Kuid(474195)

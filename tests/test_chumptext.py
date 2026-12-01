"""Tests for cdpexplorer.chumptext: an asset's ``config.chump`` as readable text.

The measure here is not what this module feels like writing: it is the
``config.txt`` the game wrote for the same asset out of the same pack, kept as
``test_files/wozek lxd2_config.txt``.  One test says our rendering is that file
byte for byte, and the rest spell out the rules that makes - the value in column
40, the two-space indent, the blank line over a container, the empty container
with nothing between its braces - so the layout is written down rather than only
implied by one long comparison.

The samples of ``test_files`` are only read; nothing is written anywhere.
"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from cdpexplorer import chumptext
from cdpexplorer.chump import ChumpError, asset_contents

SAMPLES = Path(__file__).parent / "test_files"


def config_of(stem: str) -> bytes:
    """The settings of the one asset of a sample pack, as a ``config.chump``."""
    return asset_contents(SAMPLES / stem)[0].config


# ---------------------------------------------------------------------------
# the real thing
# ---------------------------------------------------------------------------
def test_the_text_is_the_text_the_game_wrote_for_the_same_asset():
    """The game's own ``config.txt``, out of the same pack, byte for byte."""
    written = chumptext.render_bytes(config_of("wozek lxd2.cdp"))

    assert written == (SAMPLES / "wozek lxd2_config.txt").read_bytes()
    # spelled out, since the comparison above says it without saying why: the
    # file is UTF-8 with a mark on the front, and every line ends CRLF
    assert written.startswith(b"\xef\xbb\xbf\r\nkuid ")
    assert written.count(b"\r\n") == written.count(b"\n")


def test_a_pack_and_an_archive_of_the_same_asset_render_the_same(tmp_path):
    """The settings are the asset's own, whatever kind of file carried them."""
    from_pack = chumptext.render_bytes(config_of("5kuids.cdp"))
    from_archive = chumptext.render_bytes(config_of("5kuids.cmpa"))

    assert from_pack == from_archive
    assert b"\r\nkuid                                    <kuid:303030:10091>\r\n" in from_pack


def test_the_settings_leave_out_what_only_the_pack_cares_about():
    """No ``files`` and no ``compression``: the files came out, and say nothing back."""
    text = chumptext.render_text(config_of("wozek lxd2.cdp"))

    assert "mesh-table" in text and '"lxd2_bogey.im"' in text
    assert not [line for line in text.split("\r\n") if line.strip().startswith(("files", "compression"))]


# ---------------------------------------------------------------------------
# the layout, one rule at a time
# ---------------------------------------------------------------------------
def test_a_value_starts_in_column_40_and_a_long_name_still_has_two_spaces():
    text = chumptext.render_text(
        document(
            tag("kind", 0x03, b"bogey\x00"),
            tag("a-very-long-tag-name-indeed-over-forty", 0x01, struct.pack("<i", 5)),
        )
    )

    assert text.split("\r\n")[1:3] == [
        'kind                                    "bogey"',
        "a-very-long-tag-name-indeed-over-forty  5",
    ]
    assert text.split("\r\n")[1].index('"') == chumptext.VALUE_COLUMN


def test_a_container_is_named_on_its_own_line_and_indents_what_it_holds():
    text = chumptext.render_text(
        document(
            container(
                "mesh-table",
                tag("mesh", 0x03, b"lxd2.im\x00"),
                container("shadow", tag("mesh", 0x03, b"shadow.im\x00")),
            )
        )
    )

    assert text.split("\r\n") == [
        "",
        "mesh-table",
        "{",
        "  mesh" + " " * 34 + '"lxd2.im"',
        "  ",
        "  shadow",
        "  {",
        "    mesh" + " " * 32 + '"shadow.im"',
        "  }",
        "}",
        "",
    ]


def test_the_file_opens_with_an_empty_line_and_closes_with_the_last_tag():
    """Nothing after the last brace, and one empty line before anything at all."""
    text = chumptext.render_text(document(tag("kind", 0x03, b"bogey\x00")))

    assert text == '\r\nkind                                    "bogey"\r\n'


def test_an_empty_container_has_nothing_between_its_braces():
    text = chumptext.render_text(document(container("obsolete-table")))

    assert text.split("\r\n")[1:] == ["obsolete-table", "{", "}", ""]


def test_the_values_are_written_as_the_file_stores_them():
    """Numbers plain, a run of them comma separated, a kuid in brackets, a float pointed."""
    text = chumptext.render_text(
        document(
            tag("animdist", 0x01, struct.pack("<i", 5)),
            tag("trainz-build", 0x02, struct.pack("<f", 2.799999952316284)),
            tag("trackside", 0x02, struct.pack("<ff", -2.25, 0.0)),
            tag("kuid", 0x0D, struct.pack("<II", 393457, 13)),
            tag("mesh-asset", 0x0D, struct.pack("<II", 474195, 100169)),
            tag("obsolete-table", 0x05, b""),
        )
    )

    assert [line[40:] for line in text.split("\r\n")[1:7]] == [
        "5",
        "2.8",
        "-2.25,0.0",
        "<kuid:393457:13>",
        "<kuid:474195:100169>",
        "",
    ]


def test_a_string_keeps_its_own_line_breaks_and_quote_marks():
    """A description runs over as many lines as it said it would."""
    text = chumptext.render_text(
        document(tag("description", 0x03, b"one line\r\nthe next \"quoted\"\x00"))
    )

    assert text.split("\r\n")[1:] == [
        'description                             "one line',
        'the next "quoted""',
        "",
    ]


def test_a_byte_that_is_not_text_is_spelled_out_rather_than_passed_on():
    """Nothing in an asset's settings does this, and a file that does says so."""
    text = chumptext.render_text(document(tag("odd", 0x04, b"a\x00b\"c\\")))

    assert 'b"a\\x00b\\"c\\\\"' in text


def test_a_type_nobody_knows_keeps_its_number_so_nothing_is_lost():
    text = chumptext.render_text(document(tag("new-thing", 0x11, b"ab")))

    assert '11b"ab"' in text


# ---------------------------------------------------------------------------
# what cannot be rendered
# ---------------------------------------------------------------------------
def test_a_block_that_is_not_a_chump_block_says_so():
    with pytest.raises(ChumpError, match="not a chump block"):
        chumptext.render_text(b"NOTCHUMP" + b"\x00" * 32)
    with pytest.raises(ChumpError, match="at least"):
        chumptext.render_text(b"ACS$\x01\x00\x00\x00")


def test_a_tag_that_outreaches_the_block_is_a_problem_not_a_guess():
    """A length past the end is a damaged file, not a tag to read anyway."""
    body = struct.pack("<I", 400) + b"\x05name\x00" + b"\x03" + b"x" * 8
    with pytest.raises(ChumpError, match="400 bytes"):
        chumptext.render_text(b"ACS$" + struct.pack("<III", 1, 0, len(body)) + body)


# ---------------------------------------------------------------------------
# a block to render
# ---------------------------------------------------------------------------
def tag(name: str, kind: int, value: bytes) -> bytes:
    """One CHUMP tag, as the file writes it."""
    body = bytes((len(name) + 1,)) + name.encode() + b"\x00" + bytes((kind,)) + value
    return struct.pack("<I", len(body)) + body


def container(name: str, *children: bytes) -> bytes:
    """One CHUMP container tag, with its sub-tags inside it."""
    return tag(name, 0x00, b"".join(children))


def document(*tags: bytes) -> bytes:
    """A loose chump block: the header of the document these tags belong to, and them."""
    body = b"".join(tags)
    return b"ACS$" + struct.pack("<III", 1, 0, len(body)) + body

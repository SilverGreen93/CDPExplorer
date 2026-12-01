"""Tests for cdpexplorer.lzss: the files inside a pack, taken apart again.

The decoder is the one part of this program that has to be bit-exact, so the
tests are made of the two kinds of proof there are for a thing like it: the
worked examples from ``lzss-format.md``, spelled out byte by byte, and the real
files of the sample packs - checked against what a JPEG, a bitmap, an IM and a
TGA have to start with, and against each other, since the same five assets sit
in a pack and in an archive and a decoder that was guessing would not say the
same thing twice.

A damaged file is the other half of the job: the format has no checksum, so the
only thing that says a file came out wrong is its own declared length, and that
has to be a complaint rather than a half-written file.
"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from cdpexplorer.chump import AssetContents, asset_contents, read_assets
from cdpexplorer.lzss import LzssError, decode_blob

SAMPLES = Path(__file__).parent / "test_files"

#: the samples, and how many files they carry between them
SAMPLE_FILE_COUNTS = {
    "5kuids.cdp": 55,
    "5kuids.cmpa": 55,
    "wozek lxd2.cdp": 12,
    "sig_shunt.cdp2": 48,
}


def blob(header: int, payload: bytes, size: int | None = None) -> bytes:
    """One file's tag value: the four-byte length, the header byte, the payload."""
    return struct.pack("<IB", size if size is not None else len(payload), header) + payload


def decoded_of(stem: str) -> list[AssetContents]:
    """Every file of every asset of one sample pack, with its bytes as stored."""
    pack = SAMPLES / stem
    return asset_contents(pack, read_assets(pack))


def files_of(stem: str) -> dict[tuple[str, str], bytes]:
    """``{(kuid, path inside the asset): the file}`` for one sample pack."""
    found: dict[tuple[str, str], bytes] = {}
    for contents in decoded_of(stem):
        for path, stored in contents.files:
            found[(contents.asset.kuid_text, path)] = (
                decode_blob(stored) if contents.compressed else stored
            )
    return found


# ---------------------------------------------------------------------------
# the two byte-aligned methods, spelled out
# ---------------------------------------------------------------------------
def test_a_stored_blob_is_the_file_itself():
    text = b"Primary=1.jpg\r\nAlpha=1_a.bmp\r\nTile=st\r\n"
    assert decode_blob(blob(0x00, text)) == text


def test_the_byte_lzss_example_from_the_format_notes_decodes_byte_for_byte():
    """The worked example of ``lzss-format.md``: one flag word and one match.

    Twenty-six literals, a match of fourteen bytes from nineteen back - which is
    the ``=mutato1.tga\\r\\n`` the file had already written - two more literals, a
    fresh flag word of nothing, and the last seven bytes.
    """
    tag = (
        struct.pack("<IB", 49, 0x06)
        + b"\x00\x00\x00\x3c"
        + b"Primary=mutato1.tga\r\nAlpha"
        + b"\x0b\x13"
        + b"Ti"
        + b"\x00\x00\x00\x00"
        + b"le=st\r\n"
    )
    assert decode_blob(tag) == b"Primary=mutato1.tga\r\nAlpha=mutato1.tga\r\nTile=st\r\n"


def test_a_match_reaching_before_the_start_copies_zeros():
    """The window starts zero-filled, so a match with nothing behind it is zeros."""
    # one flag word with just its first bit set: a match, its three length bits
    # all zero - so three bytes - and a distance of four, with no output yet to
    # reach back into
    assert decode_blob(blob(0x06, b"\x01\x00\x00\x00\x04", size=3)) == b"\x00\x00\x00"


def test_the_token_variant_of_the_byte_lzss():
    """Modes 1 and 2 with a method under 7: no pack in the wild is written so.

    A single literal, a match of four from one back, then a run of three
    literals - what a file that does not use the Huffman trees is made of.
    """
    tag = (
        struct.pack("<IB", 8, 0x16)
        + b"\x14\x00\x00\x00"  # 00 a literal, 1 a match, 01 a run of literals
        + b"A"
        + b"\x01\x10"  # the token: distance 1, length code 1, so four bytes
        + b"\x00"  # and the run is three bytes long
        + b"def"
    )
    assert decode_blob(tag) == b"AAAAAdef"


# ---------------------------------------------------------------------------
# the samples, which are the proof that matters
# ---------------------------------------------------------------------------
def test_every_file_of_every_sample_comes_out_at_the_length_it_declares():
    """One wrong byte anywhere in a Huffman stream and a length stops matching."""
    for stem, expected in SAMPLE_FILE_COUNTS.items():
        contents = decoded_of(stem)
        seen = 0
        for item in contents:
            assert item.compressed, f"{stem}: this test is about the compressed files"
            for path, stored in item.files:
                declared = struct.unpack_from("<I", stored, 0)[0]
                assert len(decode_blob(stored)) == declared, f"{stem}: {path}"
                seen += 1
        assert seen == expected, stem


def test_the_texture_descriptions_are_plain_text_as_they_should_be():
    """Known plaintext: what these files have to say, word for word."""
    assert files_of("5kuids.cdp")[("<kuid:303030:10091>", "1-1_a.texture.txt")] == (
        b"Primary=1.jpg\r\nAlpha=1_a.bmp\r\nTile=st\r\n"
    )
    assert files_of("wozek lxd2.cdp")[("<kuid:393457:13>", "lxd2_shadow/black.texture.txt")] == (
        b"Primary=black.tga\r\nTile=st\r\n"
    )


@pytest.mark.parametrize(
    "path,magic",
    [
        ("1.im", b"JIRF"),
        ("1.jpg", b"\xff\xd8\xff\xe0"),
        ("1_a.bmp", b"BM"),
    ],
)
def test_the_huffman_streams_come_out_as_the_files_they_claim_to_be(path, magic):
    """A tree decoded one bit wrong gives noise, not a JPEG header."""
    files = files_of("5kuids.cdp")
    assert files[("<kuid:303030:10091>", path)].startswith(magic)


def test_a_file_at_the_start_of_a_huffman_stream_keeps_its_tga_header():
    """A texture's first bytes come out exactly, which is where a wrong tree shows first.

    The TGA header is a run of zeros with the shape of the picture after it, and
    the window those zeros are copied from starts empty: 32 by 32 at 24 bits.
    """
    data = files_of("wozek lxd2.cdp")[("<kuid:393457:13>", "lxd2_shadow/black.tga")]
    assert data[:18] == b"\x00\x00\x02\x00" + b"\x00" * 8 + b" \x00 \x00\x18\x00"
    assert len(data) == 3090


def test_a_pack_and_an_archive_of_the_same_assets_give_the_same_files():
    """The same five assets, once in a pack and once in an archive.

    The two cut their records differently, so this checks the walking as much as
    the decoding: every path, and every byte of every file, is the same answer
    twice over.
    """
    assert files_of("5kuids.cdp") == files_of("5kuids.cmpa")


# ---------------------------------------------------------------------------
# when the bytes are wrong
# ---------------------------------------------------------------------------
def test_a_file_that_does_not_come_out_at_its_own_length_says_so():
    """The format has no checksum, so a length that does not add up is the only tell."""
    with pytest.raises(LzssError) as caught:
        decode_blob(blob(0x00, b"three", size=9))
    assert "9 bytes" in str(caught.value)
    assert "5 bytes" in str(caught.value)


def test_a_huffman_file_whose_length_does_not_add_up_is_caught():
    """The damaged-file case of the format notes: garbage, then a short output.

    The archive's structure is fine and one byte inside the stream is not, so
    nothing complains until the file comes out a different length from the one
    its header declared - which is the only tell the format has.
    """
    stored = dict(decoded_of("wozek lxd2.cdp")[0].files)["lxd2_shadow/black.tga"]
    size, header = struct.unpack_from("<I", stored, 0)[0], stored[4]
    one_byte_more = struct.pack("<IB", size + 1, header) + stored[5:]

    with pytest.raises(LzssError, match="bytes"):
        decode_blob(one_byte_more)


def test_a_payload_that_runs_out_names_the_trouble_not_the_index_error():
    with pytest.raises(LzssError, match="ended before"):
        decode_blob(blob(0x06, b"\xff\xff\xff\xff", size=100))


def test_a_mode_the_game_never_writes_is_an_error():
    with pytest.raises(LzssError, match="mode"):
        decode_blob(blob(0x39, b"anything", size=9))


def test_a_tag_too_short_to_hold_anything_is_an_error():
    with pytest.raises(LzssError):
        decode_blob(b"\x01\x00")

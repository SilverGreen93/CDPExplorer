"""Tests for cdpexplorer.cmpa: the CMPA archive Content Manager Plus writes.

``tests/test_files/5kuids.cmpa`` holds the same five assets as ``5kuids.cdp``,
written by CMP rather than by the game: the same tags, the same files with the
same bytes in them, packaged as one chump document per asset instead of one
document holding all five.  So the archive's listing can be checked against the
pack's, and against the CSV and the two text listings the old program wrote
beside them.

The two orders differ, and that is the archive's own doing: a pack names its
assets in its ``contents-table`` while an archive is walked through its records,
and CMP wrote ``<kuid:303030:10092>`` second where the pack writes it third.  A
test that depends on order says which order it means.

An archive that is not the sample - a version 1 header, a record cut short, a
kuid that disagrees with its own asset - is written out here in the shapes
``cmpa-format.md`` describes.  ``tests/test_files`` is only ever read.
"""

from __future__ import annotations

import csv
import io
import struct
from pathlib import Path

import pytest

from cdpexplorer.asset import COL_FILENAME, COLUMNS
from cdpexplorer.chump import (
    CHUMP_MAGIC,
    CMPA_MAGIC,
    ChumpError,
    extract_asset,
    extract_assets,
    read_assets,
    read_assets_from,
)
from cdpexplorer.cmpa import CMPA_END_MARKER, RECORD_HEADER_SIZE
from cdpexplorer.cmpa import read_assets_from as read_archive_from
from cdpexplorer.export import asset_list_text, csv_text, kuid_list_text
from cdpexplorer.kuid import Kuid

SAMPLES = Path(__file__).parent / "test_files"

#: the sample archive, and the pack of the same five assets beside it
ARCHIVE = SAMPLES / "5kuids.cmpa"
PACK = SAMPLES / "5kuids.cdp"

#: the order the archive's records run in, which is not the order the pack's
#: ``contents-table`` names the same assets in
RECORD_ORDER = [
    "<kuid:303030:10091>",
    "<kuid:303030:10092>",
    "<kuid:5699:3200131>",
    "<kuid:5699:320014>",
    "<kuid:5699:223000>",
]

#: the tag types an archive written here is built out of
CONTAINER, STRING, BINARY, KUID_TAG = 0x00, 0x03, 0x04, 0x0D


def read_as_written(path: Path) -> str:
    """A text file as it stands on disk: BOM off, line endings exactly as they are."""
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        return stream.read()


def rows_of(text: str) -> list[list[str]]:
    """A CSV listing as rows."""
    return list(csv.reader(io.StringIO(text)))


def by_kuid(assets: list, kuid_text: str):
    """The one asset of ``assets`` with that kuid, for a test about one asset."""
    return next(asset for asset in assets if asset.kuid_text == kuid_text)


# ---------------------------------------------------------------------------
# writing an archive, for the shapes the sample does not cover
# ---------------------------------------------------------------------------
def tag(name: str, tag_type: int, value: bytes) -> bytes:
    """One chump tag: length, name length, name, NUL, type, value."""
    encoded = name.encode("utf-8")
    return (
        struct.pack("<IB", len(encoded) + 3 + len(value), len(encoded) + 1)
        + encoded
        + b"\x00"
        + bytes((tag_type,))
        + value
    )


def container(name: str, *children: bytes) -> bytes:
    """A chump container tag, holding the tags given."""
    return tag(name, CONTAINER, b"".join(children))


def document(*tags: bytes) -> bytes:
    """A chump document holding the tags given, header and all."""
    body = b"".join(tags)
    return CHUMP_MAGIC + struct.pack("<III", 1, 0, len(body)) + body


def asset_document(kuid: Kuid, username: str, *files: str) -> bytes:
    """One asset's record document: its config tags, then compression and files.

    That is the order the format note describes for a record.  The files hold
    make-believe bytes: an archive's contents are what it carries, not what a
    listing reads.
    """
    return document(
        tag("kuid", KUID_TAG, kuid.kuid_bytes),
        tag("kind", STRING, b"scenery\x00"),
        tag("username", STRING, username.encode("utf-8") + b"\x00"),
        tag("trainz-build", STRING, b"2.8\x00"),
        tag("compression", STRING, b"LZSS\x00"),
        container("files", *(tag(name, BINARY, b"whatever the file holds") for name in files)),
    )


def archive_bytes(
    *records: tuple[Kuid, bytes],
    version: int = 0,
    build: float = 3.1,
    archive_id: int = 0x186A2,
    declared_size: int | None = None,
    end_marker: bytes = CMPA_END_MARKER,
) -> bytes:
    """An archive out of the records given, each a kuid and a chump document.

    A record's end offset is an absolute position, as the format says, so the
    offsets are counted out here.  ``declared_size`` and ``end_marker`` are left
    to be wrong on purpose, for the damaged files of ``cmpa-format.md``.
    """
    records_at = 16 if version == 0 else 20
    body = bytearray()
    position = records_at
    for kuid, record_document in records:
        end = position + RECORD_HEADER_SIZE + len(record_document)
        body += kuid.reversed_bytes + struct.pack("<I", end) + record_document
        position = end
    body += end_marker

    header = CMPA_MAGIC + struct.pack("<I", version)
    if version:
        header += struct.pack("<f", build)
    header += struct.pack("<II", declared_size or records_at + len(body), archive_id)
    return header + bytes(body)


# ---------------------------------------------------------------------------
# opening an archive
# ---------------------------------------------------------------------------
def test_an_archive_lists_every_asset_it_holds():
    assets = read_assets(ARCHIVE)

    assert len(assets) == 5, "the sample archive holds five assets"
    for asset in assets:
        assert asset.kuid.kuid_bytes != b"\x00" * 8, "an asset with no kuid is not an asset"
        assert asset.username, "every asset here has a name of its own"
        assert asset.kind, "every asset here says what kind it is"


def test_the_records_are_walked_in_the_order_the_archive_holds_them():
    """The record headers are the index, so their order is the listing's order.

    It is not the pack's order: CMP put the second scenery asset directly after
    the first, where the pack has a piece of track between them.
    """
    assert [asset.kuid_text for asset in read_assets(ARCHIVE)] == RECORD_ORDER
    assert [asset.kuid_text for asset in read_assets(PACK)] != RECORD_ORDER


def test_an_archive_under_the_wrong_ending_is_still_an_archive(tmp_path):
    """A pack is opened for what it starts with, and so is an archive."""
    named_as_a_pack = tmp_path / "renamed.cdp"
    named_as_a_pack.write_bytes(ARCHIVE.read_bytes())

    assert [asset.kuid_text for asset in read_assets(named_as_a_pack)] == RECORD_ORDER


def test_a_pack_under_the_archive_ending_is_still_a_pack(tmp_path):
    named_as_an_archive = tmp_path / "renamed.cmpa"
    named_as_an_archive.write_bytes(PACK.read_bytes())

    assert [asset.kuid_text for asset in read_assets(named_as_an_archive)] == [
        asset.kuid_text for asset in read_assets(PACK)
    ]


def test_the_listing_keeps_the_path_it_was_given():
    """The Filename column answers "which file did this row come from?"."""
    for asset in read_assets(ARCHIVE):
        assert asset.source == ARCHIVE
        assert asset.row()[COL_FILENAME] == str(ARCHIVE)


def test_the_archive_says_its_version_and_the_build_that_wrote_it():
    """What the header says about itself, kept for the tree to write after the name.

    The sample archive is written with the version 0 header, which has no build
    field at all, so its note is a version and nothing else.  A version 1 header
    names the Trainz build that made the archive, and that is worth showing - it
    is a number of the file, not one of the assets inside it.
    """
    for asset in read_assets(ARCHIVE):
        assert asset.file_note == "v0"

    written = archive_bytes(
        (Kuid("<kuid:1:2>"), asset_document(Kuid("<kuid:1:2>"), "a signal box")),
        version=1,
        build=3.3,
    )
    assert read_archive_from(written, Path("test.cmpa"))[0].file_note == "v1, b3.3"


def test_a_cdp_has_nothing_of_its_own_to_say():
    """The note is an archive's; a pack's branch is its name and nothing more."""
    for asset in read_assets(PACK):
        assert asset.file_note == ""


# ---------------------------------------------------------------------------
# the archive and the pack, side by side
# ---------------------------------------------------------------------------
def test_the_archive_and_the_pack_list_the_same_assets_with_the_same_words():
    """Every column of every row, against the pack that holds the same assets.

    Compared sorted by kuid, because the two files disagree about order and
    nothing else: an asset's tags are the same tags either way, and the listing
    is built out of them the same way.
    """
    from_archive = sorted(read_assets(ARCHIVE), key=lambda asset: asset.kuid_text)
    from_pack = sorted(read_assets(PACK), key=lambda asset: asset.kuid_text)

    assert [asset.row()[:COL_FILENAME] for asset in from_archive] == [
        asset.row()[:COL_FILENAME] for asset in from_pack
    ]


def test_the_archive_s_own_listings_match_the_ones_the_old_program_wrote():
    """The CSV and the two text files beside ``5kuids.cdp``, order aside.

    Those files were written for the pack, so rows are compared as sets of
    lines with the Filename column left out: here that column holds the
    archive's name, and the expectation files hold a relative path either way.
    """
    expected = rows_of(read_as_written(SAMPLES / "5kuids.csv"))
    assert expected[0] == list(COLUMNS)
    written = rows_of(csv_text(read_assets(ARCHIVE)))
    assert sorted(row[:COL_FILENAME] for row in written[1:]) == sorted(
        row[:COL_FILENAME] for row in expected[1:]
    )
    assert [row[COL_FILENAME] for row in written[1:]] == [str(ARCHIVE)] * 5

    assert sorted(kuid_list_text(read_assets(ARCHIVE)).split(",")) == sorted(
        read_as_written(SAMPLES / "5kuids_kuids.txt").split(",")
    )

    assert sorted(asset_list_text(read_assets(ARCHIVE)).splitlines()) == sorted(
        read_as_written(SAMPLES / "5kuids_assets.txt").splitlines()
    )


# ---------------------------------------------------------------------------
# what every asset holds, which is what the tree shows
# ---------------------------------------------------------------------------
def test_an_asset_of_an_archive_lists_the_files_it_carries_in_its_own_order():
    """The manifest of one asset, folders written as path parts.

    CMP sorted the files inside a folder where the pack left them as the author
    had them, so this is the archive's order rather than the pack's - and the
    tree is built from exactly this list, folders and all.
    """
    bridge = by_kuid(read_assets(ARCHIVE), "<kuid:5699:320014>")

    assert bridge.contents == [
        "b/b.im",
        "b/block2-block3_a.texture.txt",
        "b/block2-block4_a.texture.txt",
        "b/block2.bmp",
        "b/block3_a.bmp",
        "b/block4_a.bmp",
        "block2-block3_a.texture.txt",
        "block2-block4_a.texture.txt",
        "block2.bmp",
        "block3_a.bmp",
        "block4_a.bmp",
        "cb.im",
        "e/block2-block3_a.texture.txt",
        "e/block2-block4_a.texture.txt",
        "e/block2.bmp",
        "e/block3_a.bmp",
        "e/block4_a.bmp",
        "e/e.im",
    ]


def test_every_asset_of_the_archive_holds_what_the_pack_says_it_holds():
    """The same files, in the same folders, however the two wrote them down."""
    archive = {asset.kuid_text: asset for asset in read_assets(ARCHIVE)}
    pack = {asset.kuid_text: asset for asset in read_assets(PACK)}

    assert set(archive) == set(pack)
    for kuid_text, asset in archive.items():
        assert asset.contents, kuid_text
        assert sorted(asset.contents) == sorted(pack[kuid_text].contents), kuid_text
        for path in asset.contents:
            assert all(part for part in path.split("/")), path


def test_an_asset_remembers_its_whole_record():
    """The span an asset remembers is what to copy to write it out again.

    For an archive that is the 12-byte record header and the chump document
    after it - the CMPA version of an asset's container tag in a pack - and the
    record header itself says where the next record begins.
    """
    data = ARCHIVE.read_bytes()

    for asset in read_assets(ARCHIVE):
        span = data[asset.tag_offset:asset.tag_offset + asset.tag_size]
        assert len(span) == asset.tag_size
        # a record header writes its kuid the way a map file does, content id
        # first, which is Kuid.reversed_bytes
        assert span[:8] == asset.kuid.reversed_bytes
        assert struct.unpack("<I", span[8:12])[0] == asset.tag_offset + asset.tag_size
        assert span[RECORD_HEADER_SIZE:RECORD_HEADER_SIZE + 4] == CHUMP_MAGIC


def test_the_records_do_not_overlap_and_the_end_marker_ends_the_file():
    data = ARCHIVE.read_bytes()
    assets = read_assets(ARCHIVE)

    for earlier, later in zip(assets, assets[1:]):
        assert earlier.tag_offset + earlier.tag_size == later.tag_offset

    last = assets[-1]
    assert data[last.tag_offset + last.tag_size:] == CMPA_END_MARKER
    assert len(data) == last.tag_offset + last.tag_size + len(CMPA_END_MARKER)


# ---------------------------------------------------------------------------
# the shapes an archive arrives in
# ---------------------------------------------------------------------------
def test_an_archive_written_with_the_other_header_version_reads():
    """Version 1 puts a trainz build number between the version and the size."""
    first, second = Kuid("<kuid:1234:1>"), Kuid("<kuid:1234:2>")
    data = archive_bytes(
        (first, asset_document(first, "first thing", "a.txt")),
        (second, asset_document(second, "second thing", "b.txt")),
        version=1,
        build=3.1,
    )

    assets = read_archive_from(data, Path("BIMS.V5.Final.cmpa"))

    assert [asset.kuid_text for asset in assets] == ["<kuid:1234:1>", "<kuid:1234:2>"]
    assert [asset.username for asset in assets] == ["first thing", "second thing"]
    assert assets[1].contents == ["b.txt"]


def test_the_record_header_names_the_asset_when_its_own_tag_disagrees():
    """The archive is indexed by its record header, so that is the listing's kuid.

    A legacy built-in asset may write its ``kuid`` tag some other way, and the
    game's reader then compares the two and skips the record.  A listing is more
    use with the asset on the row the archive itself calls it by.
    """
    named = Kuid("<kuid:474195:10010>")
    disagreeing = document(
        tag("kuid", KUID_TAG, Kuid("<kuid:-1:7>").kuid_bytes),
        tag("username", STRING, b"a legacy thing\x00"),
    )

    assets = read_archive_from(archive_bytes((named, disagreeing)), Path("built in.cmpa"))

    assert len(assets) == 1
    assert assets[0].kuid_text == "<kuid:474195:10010>"
    assert assets[0].container_name == "<kuid:474195:10010>"
    assert assets[0].username == "a legacy thing"


def test_an_archive_cut_short_still_gives_up_the_assets_that_were_written():
    """A download that stopped halfway is not a file with nothing in it.

    The format note's own example is a 333 MB archive that stops at 193 MB with
    its end marker missing: the records before the cut are whole, and those are
    what a person opening the file wants to see.
    """
    first, second = Kuid("<kuid:1234:1>"), Kuid("<kuid:1234:2>")
    whole = archive_bytes(
        (first, asset_document(first, "first thing", "a.txt")),
        (second, asset_document(second, "second thing", "b.txt")),
    )

    assets = read_archive_from(whole[: len(whole) - 40], Path("half downloaded.cmpa"))

    assert [asset.kuid_text for asset in assets] == ["<kuid:1234:1>"]


def test_an_archive_that_was_never_fully_written_stops_counting_there():
    """A preallocated file leaves zeros where its records should be.

    Those read as a record for ``<kuid:0:0>`` ending at byte 0, which points
    nowhere: the walk stops there, and the assets before the hole are listed.
    """
    first = Kuid("<kuid:1234:1>")
    written = archive_bytes((first, asset_document(first, "first thing", "a.txt")))
    hole = written[: -len(CMPA_END_MARKER)] + b"\x00" * 64

    assets = read_archive_from(hole, Path("bmee20-55.cmpa"))

    assert [asset.kuid_text for asset in assets] == ["<kuid:1234:1>"]


def test_an_archive_whose_header_size_lies_still_reads(tmp_path):
    """The size field is the game's truncation check, and listing does not need it.

    A mismatch says the file is not whole; the records inside it may be, and the
    assets are listed either way.
    """
    lying = tmp_path / "wrong size.cmpa"
    lying.write_bytes(
        archive_bytes(
            (Kuid("<kuid:1234:1>"), asset_document(Kuid("<kuid:1234:1>"), "first thing", "a.txt")),
            declared_size=999999,
        )
    )

    assert [asset.username for asset in read_assets(lying)] == ["first thing"]


# ---------------------------------------------------------------------------
# what cannot be opened
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "data,about",
    [
        (b"", "is not a CMPA file"),
        (b"lde_gm\x00\x00\x00\x00\x00\x00\x00\x00", "is not a CMPA file"),
        (CMPA_MAGIC + struct.pack("<I", 2) + b"\x00" * 8, "version 2"),
        (CMPA_MAGIC + struct.pack("<I", 1) + b"\x00\x00", "ends at byte"),
        (
            archive_bytes((Kuid("<kuid:1:1>"), b"nothing a chump at all")),
            "holds no chump document",
        ),
    ],
    ids=["empty", "no signature", "a later version", "a header cut short", "a record with no document"],
)
def test_something_that_is_not_a_readable_archive_says_so(data, about):
    with pytest.raises(ChumpError) as raised:
        read_archive_from(data, Path("lde_gm.cmpa"))

    assert about in str(raised.value)
    assert "lde_gm.cmpa" in str(raised.value), "the message says which file it is about"


def test_a_record_whose_tags_do_not_add_up_says_which_archive_it_is():
    """A record that is whole but cannot be parsed is damage worth complaining about."""
    broken = archive_bytes(
        (Kuid("<kuid:1234:1>"), CHUMP_MAGIC + struct.pack("<III", 1, 0, 5) + b"\x0a\x00\x00\x00\x00")
    )

    with pytest.raises(ChumpError) as raised:
        read_archive_from(broken, Path("M_Udar.cmpa"))

    assert "M_Udar.cmpa" in str(raised.value)
    assert "the tag at byte" in str(raised.value)


# ---------------------------------------------------------------------------
# taking an asset out
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("kuid_text", RECORD_ORDER)
def test_an_asset_taken_out_of_an_archive_is_a_pack_that_reads_back(kuid_text):
    """An archive is a way of carrying assets, not a way of handing one over.

    What comes out is an ordinary CDP pack - what the game reads, and what the
    window's extraction writes - and it holds the asset that went in, its files
    and folders with it.
    """
    asset = by_kuid(read_assets(ARCHIVE), kuid_text)

    packed = extract_asset(ARCHIVE, asset=asset)

    listed = read_assets_from(packed, Path("extracted.cdp"))
    assert [each.kuid_text for each in listed] == [kuid_text]
    assert listed[0].username == asset.username
    assert sorted(listed[0].contents) == sorted(asset.contents)


def test_an_archive_asset_whose_bytes_match_the_pack_s_comes_out_byte_for_byte():
    """Two of the five assets are written the same way in both files.

    The other three carry the same files, but CMP wrote them in a different
    order inside their folders, so only this pair can be compared whole.
    """
    for kuid_text in ("<kuid:303030:10091>", "<kuid:303030:10092>"):
        from_archive = extract_asset(ARCHIVE, asset=by_kuid(read_assets(ARCHIVE), kuid_text))
        from_pack = extract_asset(PACK, asset=by_kuid(read_assets(PACK), kuid_text))

        assert from_archive == from_pack, kuid_text


def test_every_asset_of_an_archive_comes_out_of_one_reading():
    """The whole archive at once, which is what "Extract as individual CDPs..." asks."""
    packed = extract_assets(ARCHIVE)

    assert [asset.kuid_text for asset, _ in packed] == RECORD_ORDER
    for asset, data in packed:
        assert data == extract_asset(ARCHIVE, asset=asset)


def test_an_asset_cannot_be_asked_of_the_other_kind_of_file():
    """The asset remembers the file it came from, and that is what is checked."""
    from_archive = read_assets(ARCHIVE)
    from_pack = read_assets(PACK)

    with pytest.raises(ChumpError) as asked_of_a_pack:
        extract_assets(PACK, [from_archive[0]])
    assert "is not" in str(asked_of_a_pack.value)

    with pytest.raises(ChumpError) as asked_of_an_archive:
        extract_assets(ARCHIVE, [from_pack[0]])
    assert "is not" in str(asked_of_an_archive.value)

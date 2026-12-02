"""Tests for cdpexplorer.chump: opening the sample CDP files and listing what is in them.

``tests/test_files`` holds three packs the old program read, with the CSV
listing, the asset list and the kuid list it wrote for each one beside them:
the reader has to say the same thing.  ``5kuids.cdp`` is five small assets of
two kinds, ``wozek lxd2.cdp`` is one bogey in a pack of its own - the shape of
file this program produces when it extracts an asset - and ``sig_shunt.cdp2``
is four signals in a pack that carries the other ending, which is what the game
calls a downloaded pack.

The Filename column of a listing is the path the program was given, which is a
different string on every machine, so the expectation files hold just the file
name and the tests compare the rest of the columns; one test of its own checks
that the column really does carry the path that was passed in.  The shunter's
listing was written as the grid shows a listing, without that column, and is
compared over the columns it has.
"""

from __future__ import annotations

import csv
import io
import shutil
import struct
import zipfile
from pathlib import Path

import pytest

from cdpexplorer import chump
from cdpexplorer.asset import COL_DESCRIPTION, COL_FILENAME, COLUMNS, GRID_COLUMNS
from cdpexplorer.chump import (
    CHUMP_MAGIC,
    HEADER_SIZE,
    KUID_BYTES,
    ChumpError,
    SavePolicy,
    asset_contents,
    extract_asset,
    extract_assets,
    pack_assets,
    read_assets,
    read_assets_from,
    target_path,
    write_asset,
)
from cdpexplorer.export import asset_list_text, csv_text, kuid_list_text
from cdpexplorer.kuid import Kuid

SAMPLES = Path(__file__).parent / "test_files"

#: the sample packs, by the stem they share with their expected listings
STEMS = ["5kuids", "wozek lxd2", "sig_shunt"]


def sample(stem: str) -> Path:
    """One of the sample packs, by absolute path.

    The stem is the name both the pack and its expectation files go by; only
    the shunter is a ``.cdp2``, which is the ending the game gave that pack, and
    a pack is read the same way whatever it is called.
    """
    for suffix in (".cdp", ".cdp2"):
        path = (SAMPLES / f"{stem}{suffix}").resolve()
        if path.is_file():
            return path
    raise AssertionError(f"no sample called {stem}")


def read_as_written(path: Path) -> str:
    """A text file as it stands on disk: BOM off, line endings exactly as they are.

    ``Path.read_text`` only grew a ``newline`` argument in 3.13 and this package
    still supports 3.9, so the file is opened and read whole.
    """
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        return stream.read()


def rows_of(text: str) -> list[list[str]]:
    """A CSV listing as rows, with the line endings already dealt with."""
    return list(csv.reader(io.StringIO(text)))


# ---------------------------------------------------------------------------
# opening a pack
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("stem", STEMS)
def test_a_pack_opens_and_lists_every_asset_it_holds(stem):
    assets = read_assets(sample(stem))
    assert assets, f"{stem}.cdp listed nothing"
    for asset in assets:
        assert asset.kuid.kuid_bytes != b"\x00" * 8, "an asset with no kuid is not an asset"
        assert asset.username, "every asset in these samples has a name of its own"
        assert asset.kind, "every asset in these samples says what kind it is"


@pytest.mark.parametrize(
    "stem,expected",
    [
        (
            "5kuids",
            [
                "<kuid:303030:10091>",
                "<kuid:5699:3200131>",
                "<kuid:303030:10092>",
                "<kuid:5699:320014>",
                "<kuid:5699:223000>",
            ],
        ),
        ("wozek lxd2", ["<kuid:393457:13>"]),
        (
            "sig_shunt",
            [
                "<kuid:330374:1142>",
                "<kuid:330374:1143>",
                "<kuid:330374:1144>",
                "<kuid:330374:1145>",
            ],
        ),
    ],
)
def test_the_assets_come_out_in_the_order_the_file_lists_them(stem, expected):
    assert [asset.kuid_text for asset in read_assets(sample(stem))] == expected


def test_each_kind_of_asset_is_described_by_its_own_tags():
    """The listing's columns come from the tags, and the samples cover four kinds."""
    rows = {asset.kuid_text: asset for asset in read_assets(sample("5kuids"))}

    scenery = rows["<kuid:303030:10091>"]
    assert (scenery.username, scenery.kind, scenery.category_class) == ("Al_trava_1", "scenery", "BH")
    assert (scenery.trainz_build_text, scenery.category_region, scenery.category_era) == ("1.0", "SU", "1950s")

    track = rows["<kuid:5699:223000>"]
    assert (track.username, track.kind, track.category_class) == ("1w ancor", "track", "WX")
    assert (track.trainz_build_text, track.category_region, track.category_era) == ("1.3", "RO", "2000s")

    bogey = read_assets(sample("wozek lxd2"))[0]
    assert (bogey.username, bogey.kind, bogey.category_class) == ("wozek lxd2 268", "bogey", "AC")
    assert (bogey.trainz_build_text, bogey.category_region, bogey.category_era) == ("1.5", "PL", "1960s")
    assert bogey.trainz_build == 1.5

    signal = read_assets(sample("sig_shunt"))[1]
    assert (signal.username, signal.kind, signal.category_class) == (
        "Sig AS mechanical shunting disc single elevated RH",
        "mosignal",
        "WA",
    )
    assert (signal.trainz_build_text, signal.category_region) == ("2.8", "uk")
    assert signal.category_era == "", "this pack names no era for its signals"
    assert signal.description.startswith("A mechanical shunting disc signal as produced by the LMS"), (
        "a description long enough to need quoting in a CSV"
    )


def test_the_listing_matches_the_one_the_old_program_wrote():
    """Every column of every row, against the CSV sitting beside each sample.

    Two of those files hold a whole saved listing, Filename column and all; the
    shunter's was written out of the grid, which shows no Filename, so the
    comparison runs over whatever columns the file has.
    """
    for stem in STEMS:
        written = rows_of(csv_text(read_assets(sample(stem))))
        expected = rows_of(read_as_written(SAMPLES / f"{stem}.csv"))
        assert expected[0] in (list(COLUMNS), list(GRID_COLUMNS)), f"{stem}.csv has a header neither form uses"
        assert [row[:COL_FILENAME] for row in written[1:]] == [row[:COL_FILENAME] for row in expected[1:]]
        assert len(written) == len(expected), f"{stem}.csv holds a different number of assets"
        if len(expected[0]) == len(COLUMNS):
            # the last column of a listing is the path that was passed in, which is
            # absolute here and relative in the expectation file: the name is what
            # can be compared between machines
            names = [Path(row[COL_FILENAME]).name for row in written[1:]]
            assert names == [sample(stem).name] * len(expected[1:])


def test_the_kuid_list_matches_the_one_the_old_program_wrote():
    for stem in STEMS:
        assert kuid_list_text(read_assets(sample(stem))) == read_as_written(SAMPLES / f"{stem}_kuids.txt")


def test_the_asset_list_matches_the_one_the_old_program_wrote():
    """The kuid and the name a person calls the asset by, one asset per line.

    Compared as lines, because one of these files leaves its last line
    unterminated while the list always ends one.
    """
    for stem in STEMS:
        written = asset_list_text(read_assets(sample(stem))).splitlines()
        assert written == read_as_written(SAMPLES / f"{stem}_assets.txt").splitlines(), stem


# ---------------------------------------------------------------------------
# the file manifest every asset carries
# ---------------------------------------------------------------------------
def test_an_asset_lists_the_files_it_carries_in_the_order_of_the_pack():
    """The manifest of the sample bogey, folders written as path parts."""
    bogey = read_assets(sample("wozek lxd2"))[0]
    assert bogey.contents == [
        "lxd2_shadow/lxd2_shadow.im",
        "lxd2_shadow/black.texture.txt",
        "lxd2_shadow/black.tga",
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


def test_every_asset_of_every_sample_says_what_it_holds():
    """No pack here has an asset with no files; the folder walk never breaks."""
    for stem in STEMS:
        for asset in read_assets(sample(stem)):
            assert asset.contents, stem
            for path in asset.contents:
                assert all(part for part in path.split("/")), (stem, path)


def test_a_listing_is_written_the_way_a_spreadsheet_wants_it():
    """CRLF down the whole file, and no line after the last row.

    The expectation files are stored byte for byte (.gitattributes says so), so
    this is about the text the program makes as much as about the files: a
    description with a comma in it has to survive the quoting too.
    """
    text = csv_text(read_assets(sample("5kuids")))
    assert "\r\n" in text
    assert "\n" not in text.replace("\r\n", "")
    assert text.endswith("\r\n")
    for stem in STEMS:
        on_disk = read_as_written(SAMPLES / f"{stem}.csv")
        assert "\r\n" in on_disk and "\n" not in on_disk.replace("\r\n", "")

    crowded = read_assets(sample("5kuids"))[0]
    crowded.description = "one, two or three"
    quoted = rows_of(csv_text([crowded]))[-1]
    assert quoted[COL_DESCRIPTION] == "one, two or three"


def test_the_listing_keeps_the_path_it_was_given():
    """The Filename column is the answer to "where did this asset come from"."""
    path = sample("5kuids")
    for asset in read_assets(path):
        assert asset.source == path
        assert asset.row()[COL_FILENAME] == str(path)


# ---------------------------------------------------------------------------
# what is kept, and what is stepped over
# ---------------------------------------------------------------------------
def test_an_asset_remembers_where_it_sits_in_the_file():
    """The span an asset remembers is its own tag, length field included.

    This is what lets an asset be written back out without the pack being read
    again, so the span has to start at the tag's length and run to its end.
    """
    for stem in STEMS:
        data = sample(stem).read_bytes()
        for asset in read_assets(sample(stem)):
            span = data[asset.tag_offset : asset.tag_offset + asset.tag_size]
            assert len(span) == asset.tag_size
            assert struct.unpack("<I", span[:4])[0] + 4 == asset.tag_size
            name_size = span[4]
            assert span[5 : 5 + name_size - 1].decode("utf-8") == asset.container_name


def test_the_spans_of_the_assets_do_not_overlap():
    """Everything below an asset's own tags is stepped over, not parsed.

    Nothing in the samples is large enough to time, so the check is that the
    reader stops at the right byte: each asset's span begins where the previous
    one ends, and none of them overlap.
    """
    data = sample("5kuids").read_bytes()
    assets = read_assets(sample("5kuids"))
    spans = sorted((asset.tag_offset, asset.tag_offset + asset.tag_size) for asset in assets)
    for (_, end), (start, _) in zip(spans, spans[1:]):
        assert end <= start
    assert spans[0][0] > HEADER_SIZE, "the assets start after the header"
    assert spans[-1][1] < len(data), "the closing tags come after the last asset"


def test_reading_the_bytes_gives_the_same_assets_as_reading_the_file():
    data = sample("wozek lxd2").read_bytes()
    from_bytes = read_assets_from(data, sample("wozek lxd2"))
    from_file = read_assets(sample("wozek lxd2"))
    assert [asset.row() for asset in from_bytes] == [asset.row() for asset in from_file]


def test_a_pack_with_no_assets_container_lists_nothing():
    """A single top-level tag is a valid pack that simply holds no assets."""
    tag = struct.pack("<IB", 15, len("kind") + 1) + b"kind\x00" + struct.pack("<B", 0x03) + b"archive\x00"
    data = CHUMP_MAGIC + struct.pack("<III", 1, 0, len(tag)) + tag
    assert read_assets_from(data) == []


# ---------------------------------------------------------------------------
# what cannot be opened
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "data,reason",
    [
        (b"", "no file signature"),
        (b"not a chump at all", "not a CDP file"),
        (CHUMP_MAGIC + b"\x01\x00\x00\x00\x00\x00\x00\x00\xff\xff\xff\xff" + b"\x00", "past the end"),
    ],
    ids=["empty", "wrong magic", "truncated"],
)
def test_something_that_is_not_a_readable_pack_says_so(data, reason):
    with pytest.raises(ChumpError) as raised:
        read_assets_from(data)
    assert str(raised.value), "the message has to say what went wrong"


def test_a_file_that_is_not_there_says_which_file():
    with pytest.raises(ChumpError) as raised:
        read_assets(SAMPLES / "no such pack.cdp")
    assert "no such pack.cdp" in str(raised.value)


def test_a_pack_cut_off_in_the_middle_of_an_asset_says_so():
    data = sample("5kuids").read_bytes()
    with pytest.raises(ChumpError):
        read_assets_from(data[:1000])


@pytest.mark.parametrize(
    "harm,about",
    [
        (lambda data: data[:HEADER_SIZE + 2], "ends at byte"),
        (lambda data: data[:1000], "past the end"),
        (lambda data: data[:HEADER_SIZE] + b"\xff\xff\xff\xff\x00", "the tag at byte"),
        (lambda data: b"not a chump at all", "is not a CDP file"),
    ],
    ids=["cut inside a tag", "cut inside an asset", "a tag that lies", "wrong magic"],
)
def test_a_pack_that_does_not_add_up_says_which_pack_it_is(harm, about, tmp_path):
    """A message about a pack has to say which pack it is about.

    Several packs are open at once and the listing keeps them mixed together,
    so "the tag at byte 4711" on its own is no use to anyone: the name of the
    file is what makes the message worth reading.
    """
    broken = tmp_path / "half a pack.cdp"
    broken.write_bytes(harm(sample("5kuids").read_bytes()))

    with pytest.raises(ChumpError) as raised:
        read_assets(broken)

    message = str(raised.value)
    assert about in message
    assert "half a pack.cdp" in message


def test_extracting_from_a_pack_that_does_not_add_up_names_that_pack(tmp_path):
    broken = tmp_path / "cut away.cdp"
    broken.write_bytes(sample("5kuids").read_bytes()[:1000])

    with pytest.raises(ChumpError) as raised:
        extract_assets(broken)

    assert "cut away.cdp" in str(raised.value)


# ---------------------------------------------------------------------------
# taking an asset out
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("stem", STEMS)
def test_an_extracted_asset_is_a_pack_that_reads_back(stem):
    """What comes out of one asset reads back as that same asset."""
    source = sample(stem)
    for asset in read_assets(source):
        extracted = read_assets_from(extract_asset(source, asset=asset))
        assert len(extracted) == 1
        back = extracted[0]
        assert back.kuid == asset.kuid
        assert (back.username, back.kind, back.trainz_build_text) == (
            asset.username,
            asset.kind,
            asset.trainz_build_text,
        )


def test_an_extracted_pack_is_wrapped_the_way_the_game_wraps_one():
    """Header copied, content length counting what follows, trailer byte for byte.

    ``wozek lxd2.cdp`` is a pack the game itself wrote, so the closing tags
    of an asset taken out of it can be compared with the closing tags of the
    pack it came from.
    """
    source = sample("wozek lxd2")
    original = source.read_bytes()
    asset = read_assets(source)[0]
    packed = extract_asset(source, asset=asset)

    assert packed[:4] == CHUMP_MAGIC
    assert struct.unpack("<I", packed[12:16])[0] == len(packed) - HEADER_SIZE
    assert packed[:12] == original[:12], "an extracted asset keeps the pack version it came from"

    tail = original[original.rfind(b"\x21\x00\x00\x00\x0fcontents-table") :]
    assert packed[-len(tail) :] == tail


def test_an_asset_is_found_by_its_kuid_as_well_as_by_itself():
    source = sample("5kuids")
    wanted = read_assets(source)[2]
    by_kuid = extract_asset(source, wanted.kuid_text)
    by_asset = extract_asset(source, asset=wanted)
    assert by_kuid == by_asset
    # the same asset, spelled the way its container is named in the file
    assert extract_asset(source, wanted.container_name) == by_asset


def test_a_kuid_that_is_not_in_the_pack_says_so():
    with pytest.raises(ChumpError) as raised:
        extract_asset(sample("5kuids"), "<kuid:1:2>")
    assert "<kuid:1:2>" in str(raised.value)


def test_a_whole_pack_is_read_once_however_many_assets_come_out():
    """``extract_assets`` is the reason extracting a whole pack is not quadratic."""
    source = sample("5kuids")
    assets = read_assets(source)
    packed = extract_assets(source, assets)
    assert [(asset.kuid_text, data[:4]) for asset, data in packed] == [
        (asset.kuid_text, CHUMP_MAGIC) for asset in assets
    ]
    assert all(read_assets_from(data)[0].kuid == asset.kuid for (asset, data) in packed)


def test_an_asset_of_one_pack_cannot_be_asked_of_another():
    """The span an asset remembers belongs to the file it was read out of."""
    assets = read_assets(sample("5kuids"))
    with pytest.raises(ChumpError) as raised:
        extract_assets(sample("wozek lxd2"), assets[:1])
    assert "is not" in str(raised.value)


# ---------------------------------------------------------------------------
# several assets written as one pack
# ---------------------------------------------------------------------------
def test_packed_assets_come_back_as_one_pack_the_program_reads(tmp_path):
    """Every asset inside, named once each in the ``contents-table``."""
    source = sample("5kuids")
    assets = read_assets(source)

    written = tmp_path / "five again.cdp"
    written.write_bytes(pack_assets(assets))

    assert [asset.grid_row() for asset in read_assets(written)] == [
        asset.grid_row() for asset in assets
    ]
    assert _contents_table(written) == [asset.kuid for asset in assets]


def test_packing_the_five_assets_costs_the_same_as_the_pack_that_held_them():
    """The same asset containers, and the closing tags one pack needs."""
    assert len(pack_assets(read_assets(sample("5kuids")))) == sample("5kuids").stat().st_size


def test_a_packed_asset_is_unchanged_from_the_asset_that_came_in(tmp_path):
    """Nothing inside an asset is rewritten on the way through a new pack.

    So an asset extracted from the pack this program wrote is the same bytes as
    the same asset extracted from the pack it came out of, and the files it
    carries read back the same way.
    """
    source = sample("5kuids")
    original = read_assets(source)
    written = tmp_path / "five again.cdp"
    written.write_bytes(pack_assets(original[:3]))

    again = read_assets(written)
    assert [extract_asset(written, asset=asset) for asset in again] == [
        extract_asset(source, asset=asset) for asset in original[:3]
    ]
    assert _files_of(written) == _files_of(source)[:3]


def test_assets_from_two_kinds_of_file_go_into_one_pack(tmp_path):
    """A row from a pack and a row from an archive are one answer.

    An archive keeps its asset's tags loose rather than in a container, so the
    container a pack names it by is written around them; which file an asset
    came out of is nobody's business once it is inside the pack.
    """
    from_pack = read_assets(sample("sig_shunt"))[:2]
    from_archive = read_assets(SAMPLES / "5kuids.cmpa")[:1]

    written = tmp_path / "mixed.cdp"
    written.write_bytes(pack_assets([*from_pack, *from_archive]))

    assert [asset.kuid_text for asset in read_assets(written)] == [
        asset.kuid_text for asset in [*from_pack, *from_archive]
    ]


def test_one_asset_packed_is_the_file_an_extraction_writes():
    """The same wrapping whether one asset goes in or several."""
    source = sample("wozek lxd2")
    asset = read_assets(source)[0]

    assert pack_assets([asset]) == extract_assets(source, [asset])[0][1]


def test_the_same_kuid_twice_is_refused(tmp_path):
    """The same asset open in two packs is one asset, not two to pack.

    A pack whose ``contents-table`` names a kuid twice is a pack the game reads
    one way or the other, and never the way it was written, so the run stops
    with the name of the kuid rather than writing a file nobody can load.
    """
    twin = tmp_path / "copy of 5kuids.cdp"
    shutil.copyfile(sample("5kuids"), twin)
    chosen = [read_assets(sample("5kuids"))[0], read_assets(twin)[0]]

    with pytest.raises(ChumpError) as raised:
        pack_assets(chosen)
    assert chosen[0].kuid_text in str(raised.value)


def test_packing_nothing_says_so():
    with pytest.raises(ChumpError, match="say which assets"):
        pack_assets([])


def _contents_table(path: Path) -> list[Kuid]:
    """The kuids a pack's ``contents-table`` names, in the order it names them.

    What the game reads to find its assets, so a pack that leaves one out, or
    names one that is not inside, is a pack with a missing or a second-hand
    asset in it.
    """
    data = path.read_bytes()
    reader = chump._Reader(data, path)
    chump._read_header(reader)
    end = reader.position + reader.read_u32("the content length")
    while reader.position < end:
        tag = chump._read_tag(reader)
        if tag.name == "contents-table":
            named: list[Kuid] = []
            while reader.position < tag.end:
                entry = chump._read_tag(reader)
                named.append(Kuid(data[reader.position:reader.position + KUID_BYTES]))
                reader.seek(entry.end)
            return named
        reader.seek(tag.end)
    raise AssertionError(f"{path} holds no contents-table")


def _files_of(path: Path) -> list[list[str]]:
    """The file names of every asset of a pack, in the order the pack holds them."""
    return [
        sorted(name for name, _bytes in contents.files)
        for contents in asset_contents(path)
    ]


# ---------------------------------------------------------------------------
# a .cdp2: a pack Trainz Classics named, not a pack of a different shape
# ---------------------------------------------------------------------------
def test_a_pack_named_cdp2_is_read_and_written_like_any_pack(tmp_path):
    """The name is what a person sees, the first four bytes are what it is.

    A real ``.cdp2`` turned out to be an ordinary pack under that name, so
    nothing about reading it, or writing its assets out again, asks what the
    file is called.
    """
    pack = tmp_path / "Content Dispatcher Pack.cdp2"
    shutil.copyfile(sample("5kuids"), pack)

    listed = read_assets(pack)

    assert [asset.grid_row() for asset in listed] == [
        asset.grid_row() for asset in read_assets(sample("5kuids"))
    ]
    assert [packed for _asset, packed in extract_assets(pack)] == [
        packed for _asset, packed in extract_assets(sample("5kuids"))
    ]


def test_a_file_that_is_not_a_pack_says_so_whatever_it_is_called(tmp_path):
    """The bytes decide, so an archive wearing the ``.cdp2`` name is refused."""
    target = tmp_path / "pack.cdp2"
    with zipfile.ZipFile(target, "w") as archive:
        archive.writestr("5kuids.cdp", sample("5kuids").read_bytes())

    with pytest.raises(ChumpError, match="is not a CDP file"):
        read_assets(target)


# ---------------------------------------------------------------------------
# writing one out, when a file is already in the way
# ---------------------------------------------------------------------------
@pytest.fixture
def one_asset():
    """A pack to extract, and its single asset."""
    source = sample("wozek lxd2")
    return source, read_assets(source)[0]


def test_the_file_an_asset_would_be_written_as(tmp_path):
    """The name ``write_asset`` would use, asked for before anything is written.

    The window needs this to know which files an extraction is about to
    replace - and so which ones to ask about - without writing them first.
    """
    assert target_path(tmp_path / "kuid 393457 13").name == "kuid 393457 13.cdp"
    assert target_path(tmp_path / "wozek_lxd2_268_1.5_kuid_393457_13").name == (
        "wozek_lxd2_268_1.5_kuid_393457_13.cdp"
    )
    assert target_path(tmp_path / "under.cdp2", suffix=".cdp2").name == "under.cdp2"
    assert target_path(tmp_path / "under.cdp2", suffix=".cdp").name == "under.cdp2.cdp"


def test_renaming_keeps_both_files(tmp_path, one_asset):
    source, asset = one_asset
    data = extract_asset(source, asset=asset)
    name = tmp_path / "kuid 393457 13"
    first = write_asset(data, name)
    second = write_asset(data, name, SavePolicy.RENAME)
    assert first.name == "kuid 393457 13.cdp"
    assert second != first
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "kuid 393457 13 (1).cdp",
        "kuid 393457 13.cdp",
    ]


def test_overwriting_leaves_one_file_and_the_new_bytes(tmp_path, one_asset):
    source, asset = one_asset
    target = tmp_path / "same.cdp"
    write_asset(b"older", target, SavePolicy.OVERWRITE)
    written = write_asset(extract_asset(source, asset=asset), target, SavePolicy.OVERWRITE)
    assert written == target
    assert [path.name for path in tmp_path.iterdir()] == ["same.cdp"]
    assert read_assets(written)[0].kuid == asset.kuid


def test_skipping_leaves_the_file_that_was_there(tmp_path, one_asset):
    source, asset = one_asset
    target = tmp_path / "already.cdp"
    keep = extract_asset(source, asset=asset)
    write_asset(keep, target, SavePolicy.OVERWRITE)
    assert write_asset(b"thrown away", target, SavePolicy.SKIP) is None
    assert target.read_bytes() == keep


def test_a_name_holding_a_build_number_keeps_its_dots(tmp_path, one_asset):
    """``1.5`` in the middle of a name is not an extension.

    ``Path.with_suffix`` read the first dot of ``wozek_lxd2_268_1.5_kuid_...``
    as the start of the extension and cut the identity of the asset off the end
    of its own file name.
    """
    source, asset = one_asset
    written = write_asset(extract_asset(source, asset=asset), tmp_path / "wozek_lxd2_268_1.5_kuid_393457_13")
    assert written.name == "wozek_lxd2_268_1.5_kuid_393457_13.cdp"


@pytest.mark.parametrize("suffix", [".cdp", ".cdp2"])
def test_a_pack_is_written_under_the_ending_it_is_asked_for(tmp_path, one_asset, suffix):
    """A ``.cdp2`` is the same container, so it is only a different name.

    The game hands its packs out under that ending, and a file asked for by
    name is written under that name - the numbered siblings a taken name gets
    included.  Both endings read back as the asset that went in.
    """
    source, asset = one_asset
    data = extract_asset(source, asset=asset)
    name = tmp_path / "wozek lxd2"
    first = write_asset(data, name, suffix=suffix)
    second = write_asset(data, name, SavePolicy.RENAME, suffix=suffix)

    assert first != second
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        f"wozek lxd2 (1){suffix}",
        f"wozek lxd2{suffix}",
    ]
    for path in tmp_path.iterdir():
        assert read_assets(path)[0].kuid == asset.kuid


def test_an_ending_written_into_the_name_is_not_doubled(tmp_path, one_asset):
    """A name typed out in full is the file, not a stem to hang an ending on."""
    source, asset = one_asset
    written = write_asset(
        extract_asset(source, asset=asset), tmp_path / "wozek lxd2.cdp2", suffix=".cdp2"
    )
    assert written.name == "wozek lxd2.cdp2"


@pytest.mark.parametrize(
    "spelled,expected",
    [("rename", SavePolicy.RENAME), ("OVERWRITE", SavePolicy.OVERWRITE), ("skip", SavePolicy.SKIP),
     ("nonsense", SavePolicy.RENAME), ("", SavePolicy.RENAME)],
)
def test_a_settings_file_naming_no_policy_still_means_renaming(spelled, expected):
    assert SavePolicy.parse(spelled) is expected

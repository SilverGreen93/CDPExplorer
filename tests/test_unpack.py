"""Tests for cdpexplorer.unpack: the files inside an asset, written out as files.

:mod:`cdpexplorer.extraction` writes an asset back out as a pack of its own;
this is the other question - where the textures, meshes and scripts land when
somebody asks for the files instead.  So the tests are about the shape of what
comes out: a folder per asset, named by the same pattern the settings name an
extracted asset by, with the asset's own folders inside it and the pack it came
from left out of the answer.  And about the same promises every write makes:
what happens to a file that is already there, how far along a run can tell a
progress bar it is, what a stopped run leaves behind, and what a damaged file
costs - one complaint, not the whole asset.

Everything is written into ``tmp_path``; the samples of ``test_files`` are only
ever read.  A file's count in these tests is therefore one more than the pack's
file list says: an asset's own ``config`` comes out beside its files, since a
folder of loose files without it is not an asset anybody can load.
"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from cdpexplorer.asset import Asset
from cdpexplorer.chump import SavePolicy, read_assets, target_path
from cdpexplorer.chumptext import render_text
from cdpexplorer.filenames import NameStyle
from cdpexplorer.kuid import Kuid
from cdpexplorer.unpack import (
    CONFIG_CHUMP_NAME,
    CONFIG_TEXT_NAME,
    UnpackReport,
    UnpackRequest,
    planned_files,
    unpack_file,
    unpack_to,
    write_file,
)

SAMPLES = Path(__file__).parent / "test_files"


def assets_of(*stems: str) -> list[Asset]:
    """Every asset of these sample packs, in the order the packs list them."""
    found: list[Asset] = []
    for stem in stems:
        pack = SAMPLES / stem
        if not pack.is_file():
            raise AssertionError(f"no sample called {stem}")
        found.extend(read_assets(pack))
    return found


def written_under(where: Path) -> list[str]:
    """Every file an unpacking left, as a path under the folder it was asked for."""
    return sorted(
        str(path.relative_to(where)).replace("\\", "/")
        for path in where.rglob("*")
        if path.is_file()
    )


# ---------------------------------------------------------------------------
# the shape of what comes out
# ---------------------------------------------------------------------------
def test_every_file_of_a_pack_comes_out_under_a_folder_named_for_the_asset(tmp_path):
    report = unpack_to(assets_of("5kuids.cdp"), tmp_path)

    folders = sorted(path.name for path in tmp_path.iterdir())
    assert folders == [
        "kuid 303030 10091",
        "kuid 303030 10092",
        "kuid 5699 223000",
        "kuid 5699 3200131",
        "kuid 5699 320014",
    ]
    assert report.saved == 60, "55 files and one config for each of the five assets"
    assert report.problems == []
    assert all(path.is_file() for path in report.written)


def test_the_folders_an_asset_holds_are_made_again_inside_it(tmp_path):
    unpack_to(assets_of("wozek lxd2.cdp"), tmp_path)

    written = written_under(tmp_path)
    assert "kuid 393457 13/lxd2_shadow/black.tga" in written
    assert "kuid 393457 13/hamulec.tga" in written
    assert not [part for part in written if "lxd2_shadow/" not in part and part.count("/") > 1], (
        "an asset's files are either loose or in its own folder, never in both"
    )


def test_the_naming_the_style_asks_for_is_the_naming_that_happens(tmp_path):
    style = NameStyle(pattern="$username_$kuid")
    unpack_to(assets_of("wozek lxd2.cdp"), tmp_path, style)

    assert [path.name for path in tmp_path.iterdir()] == ["wozek lxd2 268_kuid 393457 13"]


def test_the_underscores_the_settings_ask_for_are_the_ones_written(tmp_path):
    style = NameStyle(pattern="$username_$kuid", use_underscores=True)
    unpack_to(assets_of("wozek lxd2.cdp"), tmp_path, style)

    assert [path.name for path in tmp_path.iterdir()] == ["wozek_lxd2_268_kuid_393457_13"]


def test_the_pack_an_asset_came_from_is_left_out_of_the_name(tmp_path):
    """The same asset in a pack and in an archive unpacks into one and the same folder.

    Which download it came out of is not something a person unpacking fifty of
    them wants to read in a folder name, so the second copy is what the rules for
    a file that is already there make it: a numbered name beside the first.
    """
    report = unpack_to(
        assets_of("5kuids.cdp", "5kuids.cmpa"), tmp_path, NameStyle(pattern="$username")
    )

    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "0wires 0 pylons cat bridge1",
        "0wires 0 pylons cat bridge2",
        "1w ancor",
        "Al_trava_1",
        "Al_trava_2",
    ]
    assert report.saved == 120
    assert len(written_under(tmp_path)) == 120
    assert "Al_trava_1/1.jpg" in written_under(tmp_path)
    assert "Al_trava_1/1 (1).jpg" in written_under(tmp_path)


def test_the_files_that_come_out_are_the_files_the_pack_holds(tmp_path):
    """Every byte, in every path, of every file - from a pack and from an archive."""
    from_pack = tmp_path / "pack"
    from_archive = tmp_path / "archive"
    unpack_to(assets_of("5kuids.cdp"), from_pack)
    unpack_to(assets_of("5kuids.cmpa"), from_archive)

    written = written_under(from_pack)
    assert written == written_under(from_archive)
    for name in written:
        assert (from_pack / name).read_bytes() == (from_archive / name).read_bytes()


def test_the_output_folder_is_made_when_it_is_not_there(tmp_path):
    into = tmp_path / "a" / "deeper" / "folder"
    assert unpack_to(assets_of("wozek lxd2.cdp"), into).saved == 13
    assert into.is_dir()


def test_nothing_asked_for_writes_nothing(tmp_path):
    report = unpack_to([], tmp_path)
    assert (report.saved, report.skipped, report.problems) == (0, 0, [])
    assert list(tmp_path.iterdir()) == []


# ---------------------------------------------------------------------------
# the asset's own settings, which are not one of its files
# ---------------------------------------------------------------------------
def test_the_asset_comes_out_with_its_own_config(tmp_path):
    """Without its settings, a folder of meshes and textures is not an asset.

    A pack keeps them as the container the files hang under rather than as one of
    them, so they come out beside the files - as ``config.chump``, the tags as the
    game stores them, with nothing said about how the pack held the files.
    """
    unpack_to(assets_of("wozek lxd2.cdp"), tmp_path)

    written = written_under(tmp_path)
    assert "kuid 393457 13/config.chump" in written
    config = (tmp_path / "kuid 393457 13" / "config.chump").read_bytes()
    assert config[:4] == b"ACS$"

    text = render_text(config)
    assert "kuid" + " " * 36 + "<kuid:393457:13>" in text
    assert '"lxd2_bogey.im"' in text
    assert not [line for line in text.split("\r\n") if line.strip().startswith(("files", "compression"))]


def test_the_text_form_takes_the_tags_place_when_the_settings_ask(tmp_path):
    """The same settings as ``config.txt`` - and no ``config.chump`` beside it."""
    unpack_to(assets_of("wozek lxd2.cdp"), tmp_path, as_text=True)

    written = written_under(tmp_path)
    assert "kuid 393457 13/config.txt" in written
    assert not [name for name in written if name.endswith("config.chump")]
    text = (tmp_path / "kuid 393457 13" / "config.txt").read_bytes()
    assert text.startswith(b"\xef\xbb\xbf\r\nkuid ")
    assert b'"lxd2_bogey.im"' in text


def test_the_config_is_asked_about_like_every_other_file(tmp_path):
    """The names the window asks about include the config, under the name it will be written."""
    requests = [UnpackRequest(asset) for asset in assets_of("wozek lxd2.cdp")]

    assert planned_files(requests, tmp_path)[-1].name == CONFIG_CHUMP_NAME
    assert planned_files(requests, tmp_path, as_text=True)[-1].name == CONFIG_TEXT_NAME
    for as_text in (False, True):
        into = tmp_path / ("text" if as_text else "tags")
        planned = planned_files(requests, into, as_text=as_text)
        report = unpack_to(requests, into, as_text=as_text)
        assert sorted(planned) == sorted(report.written)


def test_a_part_of_an_asset_has_no_config_of_its_own(tmp_path):
    """One texture, or one folder of them, is not an asset and brings no settings."""
    bogey = assets_of("wozek lxd2.cdp")[0]
    for within in ("lxd2_shadow", "lxd2_shadow/black.tga", "wozek.texture.txt"):
        unpack_to([UnpackRequest(bogey, within)], tmp_path / within)

    assert [path.name for path in tmp_path.rglob("config.*")] == []


# ---------------------------------------------------------------------------
# one file, or one folder, rather than a whole asset
# ---------------------------------------------------------------------------
def test_only_the_folder_that_was_asked_for_is_written(tmp_path):
    """The folder clicked on, as it stands, straight in the destination.

    No folder named for the asset above it: the asset was not what was asked for,
    and a layer of its name would only be in the way of the folder that was.
    """
    bogey = assets_of("wozek lxd2.cdp")[0]
    report = unpack_to([UnpackRequest(bogey, "lxd2_shadow")], tmp_path)

    assert [path.name for path in tmp_path.iterdir()] == ["lxd2_shadow"]
    assert written_under(tmp_path) == [
        "lxd2_shadow/black.texture.txt",
        "lxd2_shadow/black.tga",
        "lxd2_shadow/lxd2_shadow.im",
    ]
    assert report.saved == 3


def test_only_the_file_that_was_asked_for_is_written(tmp_path):
    bogey = assets_of("wozek lxd2.cdp")[0]
    unpack_to([UnpackRequest(bogey, "lxd2_shadow/black.tga")], tmp_path)

    assert written_under(tmp_path) == ["lxd2_shadow/black.tga"]


def test_one_file_asked_for_by_name_is_written_where_it_was_named(tmp_path):
    """No folder structure: a person named the file, so the file is written."""
    bogey = assets_of("wozek lxd2.cdp")[0]
    destination = tmp_path / "the black one.tga"

    written = unpack_file(UnpackRequest(bogey, "lxd2_shadow/black.tga"), destination)

    assert written == destination
    assert destination.read_bytes().startswith(b"\x00\x00\x02\x00")
    assert len(destination.read_bytes()) == 3090


def test_a_file_asked_for_by_name_that_is_not_there_says_which_asset(tmp_path):
    bogey = assets_of("wozek lxd2.cdp")[0]
    with pytest.raises(ValueError, match="no-such.tga"):
        unpack_file(UnpackRequest(bogey, "no-such.tga"), tmp_path / "x.tga")


def test_a_folder_of_nothing_is_still_a_folder(tmp_path):
    """An asset can hold an empty folder, and unpacking it keeps that folder."""
    pack = one_asset_pack(
        tmp_path / "packs",
        b"LZSS\x00",
        container("empty"),
        container("sound", file_tag("cabin.txt", stored(b"\r\nsontkar switch_6.wav\r\n"))),
    )
    report = unpack_to(read_assets(pack), tmp_path, NameStyle(["username"]))

    assert (tmp_path / "one asset" / "empty").is_dir()
    assert (tmp_path / "one asset" / "sound" / "cabin.txt").read_bytes() == (
        b"\r\nsontkar switch_6.wav\r\n"
    )
    assert report.saved == 2, "the one file, and the asset's config"


def test_a_folder_two_deep_comes_out_two_deep(tmp_path):
    """An asset's folders nest as far as the pack nests them.

    The tree shows ``sound/voice`` as two branches and unpacking ``sound/voice``
    writes only what hangs under it, in a folder of that same shape.
    """
    pack = one_asset_pack(
        tmp_path / "packs",
        b"LZSS\x00",
        container(
            "sound",
            container("voice", file_tag("cabin.txt", stored(b"deep bytes"))),
            file_tag("switch.txt", stored(b"one deep")),
        ),
    )
    chosen = read_assets(pack)

    whole = unpack_to(chosen, tmp_path / "whole", NameStyle(["username"]))
    deep = unpack_to(
        [UnpackRequest(chosen[0], "sound/voice")], tmp_path / "deep", NameStyle(["username"])
    )

    assert written_under(tmp_path / "whole" / "one asset") == [
        "config.chump",
        "sound/switch.txt",
        "sound/voice/cabin.txt",
    ]
    assert written_under(tmp_path / "deep") == ["sound/voice/cabin.txt"]
    assert [path.name for path in (tmp_path / "deep").iterdir()] == ["sound"]
    assert (whole.saved, deep.saved) == (3, 1), "the whole asset has its config, the folder does not"


# ---------------------------------------------------------------------------
# a file is already there
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "policy,files,saved,skipped",
    [
        (SavePolicy.RENAME, 26, 13, 0),
        (SavePolicy.SKIP, 13, 0, 13),
        (SavePolicy.OVERWRITE, 13, 13, 0),
    ],
    ids=["rename", "skip", "overwrite"],
)
def test_what_happens_to_a_file_that_is_already_there(tmp_path, policy, files, saved, skipped):
    """The same three answers the extraction gives, for every file of the asset."""
    chosen = assets_of("wozek lxd2.cdp")
    unpack_to(chosen, tmp_path, policy=policy)
    report = unpack_to(chosen, tmp_path, policy=policy)

    assert (report.saved, report.skipped) == (saved, skipped)
    assert len(written_under(tmp_path)) == files


def test_a_numbered_name_goes_in_front_of_the_ending(tmp_path):
    """The files an asset carries are named ``hamulec.texture.txt``: the last ending is kept.

    A ``.texture.txt`` file is a texture's description, and Trainz reads it by
    that exact name, so the number goes before ``.txt`` - the same rule that puts
    it before ``.cdp`` for an extracted asset.
    """
    chosen = assets_of("wozek lxd2.cdp")
    for _ in range(3):
        unpack_to(chosen, tmp_path, NameStyle(["username"]))

    loose = sorted(path.name for path in (tmp_path / "wozek lxd2 268").iterdir())
    assert [name for name in loose if name.endswith(".txt")] == [
        "hamulec.texture (1).txt",
        "hamulec.texture (2).txt",
        "hamulec.texture.txt",
        "kolo.texture (1).txt",
        "kolo.texture (2).txt",
        "kolo.texture.txt",
        "wozek.texture (1).txt",
        "wozek.texture (2).txt",
        "wozek.texture.txt",
    ]


def test_a_file_somebody_agreed_to_replace_is_replaced(tmp_path):
    taken = tmp_path / "kuid 393457 13" / "wozek.bmp"
    taken.parent.mkdir(parents=True)
    taken.write_bytes(b"old bytes")

    report = unpack_to(
        assets_of("wozek lxd2.cdp"),
        tmp_path,
        answers={taken: SavePolicy.OVERWRITE},
    )

    assert (report.saved, report.skipped) == (13, 0)
    assert len(taken.read_bytes()) == 196664


def test_a_file_somebody_declined_to_replace_is_left_alone(tmp_path):
    taken = tmp_path / "kuid 393457 13" / "wozek.bmp"
    taken.parent.mkdir(parents=True)
    taken.write_bytes(b"old bytes")

    report = unpack_to(assets_of("wozek lxd2.cdp"), tmp_path, answers={taken: SavePolicy.SKIP})

    assert (report.saved, report.skipped) == (12, 1)
    assert taken.read_bytes() == b"old bytes"
    assert not (taken.parent / "wozek (1).bmp").exists(), "and no numbered copy beside it"


def test_two_assets_named_the_same_keep_both_of_their_files(tmp_path):
    """Naming by a part the two assets share still leaves both of them written."""
    chosen = assets_of("5kuids.cdp")
    for asset in chosen:
        asset.username = "the same thing"

    report = unpack_to(chosen, tmp_path, NameStyle(["username"]))

    assert report.saved == 60
    assert len(written_under(tmp_path)) == 60, "five configs wanting one name keeps five of them"


def test_an_answer_covers_one_file_and_not_the_next_one_wanting_the_same_name(tmp_path):
    """The same asset from a pack and from an archive, both wanting one name.

    One box was asked about ``1.jpg`` and one answer given, so the first copy
    replaces the file that was there.  The second copy wants the very same name
    and nobody has been asked about that - so both are kept, which is the answer
    for a name two assets of one run share.
    """
    chosen = assets_of("5kuids.cdp")[:1] + assets_of("5kuids.cmpa")[:1]
    assert [asset.username for asset in chosen] == ["Al_trava_1", "Al_trava_1"]
    taken = tmp_path / "Al_trava_1" / "1.jpg"
    taken.parent.mkdir(parents=True)
    taken.write_bytes(b"old bytes")

    report = unpack_to(chosen, tmp_path, NameStyle(["username"]), answers={taken: SavePolicy.OVERWRITE})

    assert report.saved == 10
    assert sorted(path.name for path in (tmp_path / "Al_trava_1").iterdir()) == [
        "1 (1).im",
        "1 (1).jpg",
        "1-1_a.texture (1).txt",
        "1-1_a.texture.txt",
        "1.im",
        "1.jpg",
        "1_a (1).bmp",
        "1_a.bmp",
        "config (1).chump",
        "config.chump",
    ]
    assert len(taken.read_bytes()) == 37694, "the file that was there was replaced once"


def test_a_name_asked_for_that_is_already_there_can_be_kept(tmp_path):
    """``unpack_file`` obeys the same three answers as every other write."""
    bogey = assets_of("wozek lxd2.cdp")[0]
    request = UnpackRequest(bogey, "wozek.texture.txt")
    taken = tmp_path / "kept.txt"
    taken.write_bytes(b"mine")

    assert unpack_file(request, taken, SavePolicy.SKIP) is None
    assert taken.read_bytes() == b"mine"

    written = unpack_file(request, taken, SavePolicy.OVERWRITE)
    assert written == taken and len(taken.read_bytes()) == 28


# ---------------------------------------------------------------------------
# what the window asks about, and what the run writes, are the same files
# ---------------------------------------------------------------------------
def test_the_files_a_run_would_write_are_the_files_it_says_it_would(tmp_path):
    """The window asks about these names before anything is read."""
    style = NameStyle(pattern="$username")
    requests = [UnpackRequest(asset) for asset in assets_of("5kuids.cdp")]
    planned = planned_files(requests, tmp_path, style)

    report = unpack_to(requests, tmp_path, style)

    assert sorted(planned) == sorted(report.written)


def test_a_folder_inside_an_asset_is_planned_where_it_will_be_written(tmp_path):
    """The window asks about three files, and three are the ones the run writes."""
    bogey = assets_of("wozek lxd2.cdp")[0]
    request = UnpackRequest(bogey, "lxd2_shadow")
    planned = planned_files([request], tmp_path)

    assert [path.name for path in planned] == [
        "lxd2_shadow.im",
        "black.texture.txt",
        "black.tga",
    ], "in the order the pack lists them, which is the order the run writes them"
    assert all(path.parent.name == "lxd2_shadow" for path in planned)
    unpack_to([request], tmp_path / "written")
    assert len(written_under(tmp_path / "written")) == 3


# ---------------------------------------------------------------------------
# how a run reports itself, and how it is stopped
# ---------------------------------------------------------------------------
def test_progress_is_told_after_every_file(tmp_path):
    chosen = assets_of("5kuids.cdp")
    seen: list[tuple[int, int]] = []
    unpack_to(chosen, tmp_path, progress=lambda done, total: seen.append((done, total)))

    total = 60
    assert seen == [(n, total) for n in range(1, total + 1)]


def test_a_run_that_is_asked_to_stop_leaves_what_it_wrote(tmp_path):
    chosen = assets_of("5kuids.cdp")

    def after_two_files() -> bool:
        return len(list((tmp_path / "kuid 303030 10091").glob("*"))) >= 2

    report = unpack_to(chosen, tmp_path, stop=after_two_files)
    assert report.saved == 2
    assert report.summary == "2 files saved"


def test_stopped_before_it_starts_writes_nothing(tmp_path):
    report = unpack_to(assets_of("5kuids.cdp"), tmp_path, stop=lambda: True)
    assert report.saved == 0
    assert list(tmp_path.iterdir()) == []


def test_a_pack_is_only_read_once_however_many_of_its_files_come_out(tmp_path, monkeypatch):
    """Grouped by the pack they came from, so a big pack is read once, not fifty times."""
    from cdpexplorer import unpack as unpacking

    reads: list[Path] = []
    real = unpacking.asset_contents

    def counting(source, assets=None):
        reads.append(Path(source))
        return real(source, assets)

    monkeypatch.setattr(unpacking, "asset_contents", counting)
    unpack_to(assets_of("5kuids.cdp"), tmp_path)

    assert reads == [SAMPLES / "5kuids.cdp"]


# ---------------------------------------------------------------------------
# when something cannot be read or written
# ---------------------------------------------------------------------------
def test_a_pack_that_cannot_be_read_is_a_problem_not_a_crash(tmp_path):
    missing = Asset(kuid=Kuid("<kuid:1:2>"), source=tmp_path / "gone.cdp", contents=["a.im"])
    report = unpack_to([missing], tmp_path)

    assert report.saved == 0
    assert len(report.problems) == 1
    assert "gone.cdp" in report.problems[0][1]
    assert report.summary == "0 files saved, 1 failed"


def test_a_damaged_file_is_one_complaint_and_the_rest_of_the_asset_still_comes_out(tmp_path):
    """One wrong byte in the pack, and the file that holds it is the only loser."""
    broken = file_tag("mesh.im", struct.pack("<IB", 4000, 0x00) + b"only eleven")
    pack = one_asset_pack(
        tmp_path / "packs",
        b"LZSS\x00",
        broken,
        file_tag("good.texture.txt", stored(b"Primary=good.bmp\r\nTile=st\r\n")),
    )
    report = unpack_to(read_assets(pack), tmp_path, NameStyle(["username"]))

    assert report.saved == 2, "the one good file, and the asset's config"
    assert len(report.problems) == 1
    assert "mesh.im" in report.problems[0][1]
    good = tmp_path / "one asset" / "good.texture.txt"
    assert good.read_bytes() == b"Primary=good.bmp\r\nTile=st\r\n"
    assert report.summary == "2 files saved, 1 failed"


def test_an_asset_that_carries_no_compression_is_written_as_it_stands(tmp_path):
    """A CMPA may store its files plain: no header to take off, nothing to decode."""
    pack = one_asset_pack(
        tmp_path / "packs",
        b"",
        file_tag("plain.txt", b"just bytes"),
        container("sound", file_tag("cabin.txt", b"\r\nsontkar switch_6.wav\r\n")),
    )
    report = unpack_to(read_assets(pack), tmp_path, NameStyle(["username"]))

    assert report.saved == 3
    assert report.problems == []
    under = tmp_path / "one asset"
    assert written_under(under) == ["config.chump", "plain.txt", "sound/cabin.txt"]
    assert (under / "plain.txt").read_bytes() == b"just bytes"


def test_a_file_that_cannot_be_written_is_reported_and_the_run_carries_on(tmp_path, monkeypatch):
    """A full disk or a locked file is one problem per file, and the rest are written."""
    from cdpexplorer import unpack as unpacking

    real = unpacking.write_file

    def refusing(data, target, policy=SavePolicy.RENAME):
        if target.name == "hamulec.tga":
            raise OSError("the disk is not having it")
        return real(data, target, policy)

    monkeypatch.setattr(unpacking, "write_file", refusing)
    report = unpack_to(assets_of("wozek lxd2.cdp"), tmp_path)

    assert report.saved == 12
    assert len(report.problems) == 1
    assert "hamulec.tga" in report.problems[0][1]
    assert "the disk is not having it" in report.problems[0][1]
    assert (tmp_path / "kuid 393457 13" / "hamulec.texture.txt").is_file(), (
        "its description is a different file, and it came out"
    )


# ---------------------------------------------------------------------------
# the report on its own
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "report,wanted",
    [
        (UnpackReport(), "0 files saved"),
        (UnpackReport(saved=1), "1 file saved"),
        (UnpackReport(saved=3), "3 files saved"),
        (UnpackReport(saved=3, skipped=1), "3 files saved, 1 skipped"),
        (UnpackReport(saved=1, problems=[(Asset(), "why")]), "1 file saved, 1 failed"),
        (UnpackReport(skipped=2, problems=[(Asset(), "why"), (Asset(), "how")]),
         "0 files saved, 2 skipped, 2 failed"),
    ],
)
def test_a_summary_says_only_what_happened(report, wanted):
    assert report.summary == wanted


# ---------------------------------------------------------------------------
# writing one file, which every write here goes through
# ---------------------------------------------------------------------------
def test_write_file_keeps_both_files_by_renaming(tmp_path):
    first = tmp_path / "sub" / "black.tga"
    assert write_file(b"one", first) == first
    assert write_file(b"two", first) == tmp_path / "sub" / "black (1).tga"
    assert write_file(b"three", first) == tmp_path / "sub" / "black (2).tga"


def test_write_file_makes_room_for_a_name_a_folder_is_already_using(tmp_path):
    """``sound`` is a folder here, so the file that wanted that name goes beside it.

    A name taken is a name taken, whatever is standing on it, and "keep both" is
    the answer that nobody has to be asked about: nothing of theirs is replaced.
    """
    folder = tmp_path / "sound"
    folder.mkdir()

    written = write_file(b"one", folder)

    assert written == tmp_path / "sound (1)"
    assert folder.is_dir()


def test_write_file_refused_by_a_folder_it_was_told_to_replace_says_so(tmp_path):
    folder = tmp_path / "sound"
    folder.mkdir()

    with pytest.raises(OSError):
        write_file(b"one", folder, SavePolicy.OVERWRITE)


# ---------------------------------------------------------------------------
# building a pack to test against
# ---------------------------------------------------------------------------
def tag(name: str, kind: int, value: bytes) -> bytes:
    """One CHUMP tag, as the pack writes it."""
    body = bytes((len(name) + 1,)) + name.encode() + b"\x00" + bytes((kind,)) + value
    return struct.pack("<I", len(body)) + body


def container(name: str, *children: bytes) -> bytes:
    """One CHUMP container tag, with its sub-tags inside it."""
    return tag(name, 0x00, b"".join(children))


def file_tag(name: str, value: bytes) -> bytes:
    """One of an asset's files, exactly as the pack stores it.

    ``value`` is the whole tag value: a blob with its four-byte length and header
    byte when the asset says ``compression "LZSS"``, and the file itself when the
    asset says no compression at all.
    """
    return tag(name, 0x04, value)


def stored(data: bytes) -> bytes:
    """A blob that turns out to be the file itself: method 0, no coding at all.

    Enough to make a pack whose ``compression`` tag says LZSS and whose files are
    readable, which is what the tests that are not about the coder need.
    """
    return struct.pack("<IB", len(data), 0x00) + data


def one_asset_pack(where: Path, compression: bytes, *files: bytes) -> Path:
    """A pack of one asset, written into ``where``, which is made if need be.

    Only what a listing and an unpacking read: the ``assets`` container, an asset
    named by its kuid, its username, its ``compression`` tag and its ``files``
    container.  The closing tags a real pack carries are nothing this reads.  The
    pack goes in a folder of its own so that it is not mistaken for one of the
    files an unpacking wrote next door.
    """
    asset = container(
        "<kuid:1234:56>",
        tag("kuid", 0x0D, struct.pack("<II", 1234, 56)),
        tag("username", 0x03, b"one asset\x00"),
        tag("compression", 0x03, compression),
        container("files", *files),
    )
    body = container("assets", asset)
    where.mkdir(parents=True, exist_ok=True)
    pack = where / "made-up.cdp"
    pack.write_bytes(b"ACS$" + struct.pack("<III", 1, 0, len(body)) + body)
    return pack

"""Tests for cdpexplorer.cli: what the switches do, and what they say about it.

The samples of ``test_files`` drive everything here, copied into a scratch
folder first: a run with no ``--output`` writes its assets beside the pack it
was given, and the repository's fixtures are only ever read.

The rule the switches follow is the one the plan for this program asks for:
every output goes where it was told, ``--details`` and ``--kuids`` with no name
go to stdout, and no ``--output`` means the folder the pack is in.  What the run
did is reported on stderr, so stdout stays exactly the data that was asked for.
"""

from __future__ import annotations

import csv
import io
import shutil
from pathlib import Path

import pytest

from cdpexplorer import __version__
from cdpexplorer.asset import COL_FILENAME
from cdpexplorer.chump import read_assets
from cdpexplorer.cli import main
from cdpexplorer.export import asset_list_text

SAMPLES = Path(__file__).parent / "test_files"


def copy(sample: str, folder: Path) -> Path:
    """A copy of a sample, because a run without ``--output`` writes beside it."""
    target = folder / sample
    shutil.copyfile(SAMPLES / sample, target)
    return target


def rows(text: str) -> list[list[str]]:
    """Whatever stdout holds, read as CSV rows."""
    return list(csv.reader(io.StringIO(text)))


def expectation(name: str) -> str:
    """One of the listing files beside the samples, as it stands on disk.

    BOM off and line endings kept, because one of them was written by a program
    that ended its last line and another did not.
    """
    with (SAMPLES / name).open("r", encoding="utf-8-sig", newline="") as stream:
        return stream.read()


# ---------------------------------------------------------------------------
# the example from the plan
# ---------------------------------------------------------------------------
def test_the_plan_example_writes_all_three_outputs(tmp_path, capsys):
    pack = copy("5kuids.cdp", tmp_path)
    out = tmp_path / "out"
    details = tmp_path / "test.csv"
    kuids = tmp_path / "kuids.txt"

    assert main([str(pack), "--output", str(out), "--details", str(details), "--kuids", str(kuids)]) == 0

    assert sorted(path.name for path in out.iterdir()) == [
        "kuid 303030 10091.cdp",
        "kuid 303030 10092.cdp",
        "kuid 5699 223000.cdp",
        "kuid 5699 3200131.cdp",
        "kuid 5699 320014.cdp",
    ]
    assert rows(details.read_text(encoding="utf-8"))[0] == [
        "KUID", "Username", "Author", "Kind", "Class", "Build", "Region", "Era", "Description", "Filename",
    ]
    assert len(rows(details.read_text(encoding="utf-8"))) == 6
    assert kuids.read_text(encoding="utf-8") == (
        "<kuid:303030:10091>,<kuid:5699:3200131>,<kuid:303030:10092>,"
        "<kuid:5699:320014>,<kuid:5699:223000>"
    )

    # nothing was asked of stdout, and nothing came out of it
    assert capsys.readouterr().out == ""


def test_the_extracted_assets_are_the_assets_of_the_pack(tmp_path):
    """Every file written reads back as the asset it was named for."""
    pack = copy("5kuids.cdp", tmp_path)
    out = tmp_path / "out"
    main([str(pack), "--output", str(out), "-q"])

    wanted = {asset.kuid_text for asset in read_assets(pack)}
    found = {asset.kuid_text for path in out.iterdir() for asset in read_assets(path)}
    assert found == wanted


# ---------------------------------------------------------------------------
# where the listings go
# ---------------------------------------------------------------------------
def test_a_listing_with_no_name_of_its_own_goes_to_stdout(tmp_path, capsys):
    pack = copy("5kuids.cdp", tmp_path)
    assert main([str(pack), "--no-extract", "--details"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("KUID,Username,Author,Kind")
    assert out.count("\r\n") == 6


def test_a_switch_left_out_altogether_is_a_switch_with_no_name(tmp_path, capsys):
    """Both listings are asked for by default: they cost nothing and are the
    quickest way to see what is in a pack."""
    pack = copy("wozek lxd2.cdp", tmp_path)
    assert main([str(pack), "-n", "-q"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("KUID,Username,Author,Kind")
    assert "<kuid:393457:13>" in out


def test_a_dash_is_another_way_of_naming_stdout(tmp_path, capsys):
    pack = copy("wozek lxd2.cdp", tmp_path)
    assert main([str(pack), "-n", "--details", "none", "--kuids", "-"]) == 0
    assert capsys.readouterr().out.strip() == "<kuid:393457:13>"


def test_one_listing_can_be_left_out_of_the_way(tmp_path, capsys):
    """``none`` is how "just the kuid list" is said without a second row of text."""
    pack = copy("wozek lxd2.cdp", tmp_path)
    assert main([str(pack), "-n", "--details", "none", "--kuids"]) == 0
    assert capsys.readouterr().out.strip() == "<kuid:393457:13>"


def test_a_listing_written_to_a_folder_that_is_not_there_yet_makes_it(tmp_path, capsys):
    pack = copy("5kuids.cdp", tmp_path)
    details = tmp_path / "deep" / "down" / "test.csv"
    assert main([str(pack), "-n", "--details", str(details), "--kuids", "none", "-q"]) == 0
    assert details.is_file()
    assert capsys.readouterr().out == ""


def test_the_report_of_a_run_never_mixes_with_its_data(tmp_path, capsys):
    """The listings go to stdout where they were asked for; the progress goes to stderr."""
    pack = copy("5kuids.cdp", tmp_path)
    out = tmp_path / "out"
    details = tmp_path / "test.csv"
    assert main([str(pack), "--output", str(out), "--details", str(details), "--kuids", "none"]) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "5 assets read from 5kuids.cdp." in captured.err
    assert "5 saved" in captured.err


def test_the_asset_list_is_one_line_per_asset(capsys, tmp_path):
    """``--list`` is the window's Export Asset list: kuid, then the name."""
    pack = copy("5kuids.cdp", tmp_path)
    assert main([str(pack), "-n", "--details", "none", "--kuids", "none", "--list"]) == 0

    assert capsys.readouterr().out.splitlines() == [
        "<kuid:303030:10091> Al_trava_1",
        "<kuid:5699:3200131> 0wires 0 pylons cat bridge1",
        "<kuid:303030:10092> Al_trava_2",
        "<kuid:5699:320014> 0wires 0 pylons cat bridge2",
        "<kuid:5699:223000> 1w ancor",
    ]


def test_the_asset_list_is_the_same_words_the_window_writes(tmp_path):
    """One function behind both, so the two listings cannot drift apart."""
    pack = copy("5kuids.cdp", tmp_path)
    target = tmp_path / "assets.txt"
    given = [str(pack), "-n", "--details", "none", "--kuids", "none", "--list", str(target)]
    assert main(given) == 0

    assert target.read_text(encoding="utf-8") == asset_list_text(read_assets(pack))


def test_the_asset_list_goes_to_the_file_it_was_named(capsys, tmp_path):
    pack = copy("wozek lxd2.cdp", tmp_path)
    target = tmp_path / "assets.txt"
    assert main([str(pack), "-n", "-q", "--list", str(target)]) == 0

    assert target.read_text(encoding="utf-8") == "<kuid:393457:13> wozek lxd2 268\n"
    assert capsys.readouterr().out.startswith("KUID,Username,Author,Kind")


def test_a_dash_with_the_asset_list_names_stdout(capsys, tmp_path):
    pack = copy("wozek lxd2.cdp", tmp_path)
    assert main([str(pack), "-n", "--details", "none", "--kuids", "none", "--list", "-"]) == 0
    assert capsys.readouterr().out.strip() == "<kuid:393457:13> wozek lxd2 268"


def test_the_asset_list_is_not_there_until_it_is_asked_for(capsys, tmp_path):
    """The two older listings come by default; this one waits to be asked."""
    pack = copy("wozek lxd2.cdp", tmp_path)
    assert main([str(pack), "-n", "-q"]) == 0

    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("KUID,Username,Author,Kind")
    assert "<kuid:393457:13> wozek lxd2 268" not in lines
    assert lines[-1] == "<kuid:393457:13>"


def test_the_asset_list_can_be_asked_for_by_itself(capsys, tmp_path):
    pack = copy("5kuids.cdp", tmp_path)
    assert main([str(pack), "-n", "--details", "none", "--kuids", "none", "-l"]) == 0

    out = capsys.readouterr().out
    assert out.count("\n") == 5
    assert out.startswith("<kuid:303030:10091> Al_trava_1")


# ---------------------------------------------------------------------------
# where the assets go
# ---------------------------------------------------------------------------
def test_no_output_folder_means_beside_the_pack(tmp_path):
    nested = tmp_path / "nested"
    nested.mkdir()
    pack = copy("wozek lxd2.cdp", nested).rename(nested / "one.cdp")
    assert main([str(pack), "-q", "--details", "none", "--kuids", "none"]) == 0
    assert sorted(path.name for path in nested.iterdir()) == ["kuid 393457 13.cdp", "one.cdp"]


def test_a_run_can_list_without_taking_anything_out(tmp_path):
    pack = copy("5kuids.cdp", tmp_path)
    assert main([str(pack), "--no-extract", "-q"]) == 0
    assert [path.name for path in tmp_path.iterdir()] == ["5kuids.cdp"]


# ---------------------------------------------------------------------------
# a pack named .cdp2, which is a pack like any other
# ---------------------------------------------------------------------------
def test_the_command_line_reads_a_pack_named_cdp2(tmp_path, capsys):
    """The pack named on the command line may carry the other ending."""
    pack = tmp_path / "Content Dispatcher Pack.cdp2"
    shutil.copyfile(SAMPLES / "5kuids.cdp", pack)

    assert main([str(pack), "-n", "-q", "--details", "none", "--kuids", "none", "--list"]) == 0

    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 5
    assert lines[0] == "<kuid:303030:10091> Al_trava_1"
    assert lines[-1] == "<kuid:5699:223000> 1w ancor"


def test_a_pack_named_cdp2_extracts_one_file_per_asset(tmp_path):
    pack = tmp_path / "pack.cdp2"
    shutil.copyfile(SAMPLES / "5kuids.cdp", pack)
    out = tmp_path / "out"

    assert main([str(pack), "-q", "--output", str(out)]) == 0

    written = sorted(out.iterdir())
    assert len(written) == 5
    assert all(path.suffix == ".cdp" for path in written)
    assert sum(len(read_assets(path)) for path in written) == 5


def test_the_cdp2_sample_gives_the_listings_written_beside_it(tmp_path, capsys):
    """The sample that carries the other ending, against its expectation files.

    ``sig_shunt.cdp2`` is a pack the game downloaded under that name, and the
    three files next to it are what the old program made of it: the asset list,
    the kuid list and the listing without the Filename column the grid does not
    show.
    """
    pack = copy("sig_shunt.cdp2", tmp_path)
    details = tmp_path / "details.csv"
    kuids = tmp_path / "kuids.txt"

    assert main([str(pack), "-n", "--details", str(details), "--kuids", str(kuids), "--list"]) == 0

    assert capsys.readouterr().out.splitlines() == expectation("sig_shunt_assets.txt").splitlines()
    assert kuids.read_text(encoding="utf-8") == expectation("sig_shunt_kuids.txt")
    written = rows(details.read_text(encoding="utf-8"))
    assert [row[:COL_FILENAME] for row in written] == [
        row[:COL_FILENAME] for row in rows(expectation("sig_shunt.csv"))
    ]


# ---------------------------------------------------------------------------
# a CMPA archive, the other file a person names on the command line
# ---------------------------------------------------------------------------
def test_the_command_line_reads_an_archive(tmp_path, capsys):
    """The same line that opens a pack opens an archive."""
    archive = copy("5kuids.cmpa", tmp_path)

    assert main([str(archive), "-n", "-q", "--details", "none", "--kuids", "none", "--list"]) == 0

    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 5
    assert lines[1] == "<kuid:303030:10092> Al_trava_2", "the order the archive's records run in"


def test_an_archive_extracts_one_cdp_file_per_asset(tmp_path):
    """What comes out of an archive is a pack, whatever went in."""
    archive = copy("5kuids.cmpa", tmp_path)
    out = tmp_path / "out"

    assert main([str(archive), "-q", "--output", str(out)]) == 0

    written = sorted(out.iterdir())
    assert len(written) == 5
    assert all(path.suffix == ".cdp" for path in written)
    assert sum(len(read_assets(path)) for path in written) == 5


def test_an_archive_gives_the_listing_written_beside_the_pack_of_the_same_assets(tmp_path):
    """The same five rows the pack gives, and a Filename column that says which."""
    archive = copy("5kuids.cmpa", tmp_path)
    details = tmp_path / "details.csv"

    assert main([str(archive), "-n", "-q", "--details", str(details), "--kuids", "none"]) == 0

    written = rows(details.read_text(encoding="utf-8"))
    assert sorted(row[:COL_FILENAME] for row in written[1:]) == sorted(
        row[:COL_FILENAME] for row in rows(expectation("5kuids.csv"))[1:]
    )
    assert {row[COL_FILENAME] for row in written[1:]} == {str(archive)}


# ---------------------------------------------------------------------------
# what the extracted files are called
# ---------------------------------------------------------------------------
def naming(tmp_path, *switches: str) -> list[str]:
    """One pack, extracted with these switches, and the names that came out."""
    pack = copy("wozek lxd2.cdp", tmp_path)
    out = tmp_path / "out"
    assert main([str(pack), "-q", "--output", str(out), "--details", "none", "--kuids", "none", *switches]) == 0
    return sorted(path.name for path in out.iterdir())


def test_the_kuid_alone_is_enough_to_name_a_file_by(tmp_path):
    assert naming(tmp_path) == ["kuid 393457 13.cdp"]


def test_the_name_parts_are_the_ones_that_were_asked_for(tmp_path):
    assert naming(tmp_path, "--name-parts", "username,KUID") == ["wozek lxd2 268 kuid 393457 13.cdp"]


def test_the_parts_can_be_joined_with_underscores(tmp_path):
    assert naming(tmp_path, "--name-parts", "username,build,KUID", "--underscores") == [
        "wozek_lxd2_268_1.5_kuid_393457_13.cdp"
    ]


def test_the_kuid2_form_carries_the_version(tmp_path):
    assert naming(tmp_path, "--kuid2") == ["kuid2 393457 13 0.cdp"]


def test_a_part_nobody_can_name_is_an_error_before_anything_is_read(tmp_path, capsys):
    pack = copy("5kuids.cdp", tmp_path)
    assert main([str(pack), "-q", "--name-parts", "colour,KUID"]) == 1
    err = capsys.readouterr().err
    assert "colour" in err
    assert "KUID, build, username" in err


def test_only_the_first_three_parts_are_taken(tmp_path):
    """The old program named a file from three parts at most, and so does this."""
    assert naming(tmp_path, "--name-parts", "KUID,build,KUID,username") == [
        "kuid 393457 13 1.5 kuid 393457 13.cdp"
    ]


# ---------------------------------------------------------------------------
# a file is already in the way
# ---------------------------------------------------------------------------
def test_running_twice_renames_the_second_set_by_default(tmp_path, capsys):
    pack = copy("wozek lxd2.cdp", tmp_path)
    out = tmp_path / "out"
    args = [str(pack), "-q", "--output", str(out), "--details", "none", "--kuids", "none"]
    main(args)
    main(args)
    assert sorted(path.name for path in out.iterdir()) == ["kuid 393457 13 (1).cdp", "kuid 393457 13.cdp"]


def test_skipping_leaves_the_file_that_was_already_there(tmp_path):
    pack = copy("wozek lxd2.cdp", tmp_path)
    out = tmp_path / "out"
    args = [str(pack), "-q", "--output", str(out), "--details", "none", "--kuids", "none"]
    first = main(args)
    again = main(args + ["--on-existing", "skip"])
    assert (first, again) == (0, 0)
    assert [path.name for path in out.iterdir()] == ["kuid 393457 13.cdp"]


def test_overwriting_keeps_one_file(tmp_path):
    pack = copy("wozek lxd2.cdp", tmp_path)
    out = tmp_path / "out"
    args = [str(pack), "-q", "--output", str(out), "--details", "none", "--kuids", "none"]
    main(args)
    main(args + ["--on-existing", "overwrite"])
    assert [path.name for path in out.iterdir()] == ["kuid 393457 13.cdp"]


def test_verbose_names_every_file_it_wrote(tmp_path, capsys):
    pack = copy("wozek lxd2.cdp", tmp_path)
    assert main([str(pack), "--verbose", "--details", "none", "--kuids", "none"]) == 0
    err = capsys.readouterr().err
    assert "kuid 393457 13.cdp" in err


# ---------------------------------------------------------------------------
# what cannot be done
# ---------------------------------------------------------------------------
def test_a_pack_that_is_not_there_says_so_and_fails(tmp_path, capsys):
    assert main([str(tmp_path / "nope.cdp")]) == 1
    assert "could not be read" in capsys.readouterr().err


def test_a_pack_that_cannot_be_understood_says_which_pack(tmp_path, capsys):
    broken = tmp_path / "broken.cdp"
    broken.write_bytes(b"not a chump at all")

    assert main([str(broken)]) == 1

    err = capsys.readouterr().err
    assert "not a CDP file" in err
    assert "broken.cdp" in err, "the message has to say which pack it is about"


def test_a_listing_that_cannot_be_written_fails_the_run(tmp_path, capsys):
    pack = copy("5kuids.cdp", tmp_path)
    somewhere = tmp_path / "listing.csv"
    somewhere.mkdir()  # a folder where a file was asked for
    assert main([str(pack), "-n", "--details", str(somewhere)]) == 1
    assert "Could not write the listing" in capsys.readouterr().err


def test_no_pack_at_all_shows_the_help_instead_of_failing_quietly(capsys):
    assert main([]) == 1
    out = capsys.readouterr().out
    assert "--output" in out and "--details" in out and "--kuids" in out


def test_the_help_says_where_each_output_goes(capsys):
    with pytest.raises(SystemExit) as raised:
        main(["--help"])
    assert raised.value.code == 0
    out = capsys.readouterr().out
    for switch in ["--output", "--details", "--kuids", "--list", "--name-parts", "--on-existing", "--no-extract"]:
        assert switch in out


def test_the_version_is_the_package_version(capsys):
    assert main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == f"CDP Explorer {__version__}"

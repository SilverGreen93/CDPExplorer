"""Tests for cdpexplorer.extraction: the steps every caller wants.

Both the window and the command line call :func:`extract_to`, so everything they
promise about an extraction is checked here - where files land, what they are
called, what happens when one is already there, how far along a progress bar can
be told it is, and what a run that was stopped part way through leaves behind.

Everything is written into ``tmp_path``; the samples of ``test_files`` are only
ever read.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from cdpexplorer.asset import Asset
from cdpexplorer.chump import SavePolicy, read_assets, target_path
from cdpexplorer.extraction import ExtractionReport, extract_to
from cdpexplorer.filenames import NameStyle
from cdpexplorer.kuid import Kuid

SAMPLES = Path(__file__).parent / "test_files"


def assets_of(*stems: str) -> list[Asset]:
    """Every asset of these sample packs, in the order the packs list them.

    The stem is the name the pack goes by, with the ending it carries: one of
    the samples is a ``.cdp2``, which is a pack like the others.
    """
    found: list[Asset] = []
    for stem in stems:
        for suffix in (".cdp", ".cdp2"):
            pack = SAMPLES / f"{stem}{suffix}"
            if pack.is_file():
                found.extend(read_assets(pack))
                break
        else:
            raise AssertionError(f"no sample called {stem}")
    return found


# ---------------------------------------------------------------------------
# writing a whole pack out
# ---------------------------------------------------------------------------
def test_every_asset_of_a_pack_becomes_a_file_of_its_own(tmp_path):
    chosen = assets_of("5kuids")
    report = extract_to(chosen, tmp_path)

    assert report.saved == len(chosen)
    assert report.skipped == 0
    assert report.problems == []
    assert len(list(tmp_path.iterdir())) == len(chosen)


def test_the_files_that_came_out_are_the_assets_that_went_in(tmp_path):
    chosen = assets_of("5kuids")
    extract_to(chosen, tmp_path)

    written = {asset.kuid_text for path in tmp_path.iterdir() for asset in read_assets(path)}
    assert written == {asset.kuid_text for asset in chosen}


def test_a_pack_is_only_read_once_however_many_assets_come_out(tmp_path, monkeypatch):
    """The assets are grouped by the pack they came from before anything is read.

    Without that grouping a folder of a hundred assets from one pack reads the
    pack a hundred times, which is the difference between a moment and a minute.
    """
    from cdpexplorer import extraction

    reads: list[Path] = []
    real = extraction.extract_assets

    def counting(source, assets=None):
        reads.append(Path(source))
        return real(source, assets)

    monkeypatch.setattr(extraction, "extract_assets", counting)
    extract_to(assets_of("5kuids"), tmp_path)

    assert reads == [SAMPLES / "5kuids.cdp"]


def test_two_packs_are_read_once_each(tmp_path, monkeypatch):
    from cdpexplorer import extraction

    reads: list[Path] = []
    real = extraction.extract_assets

    def counting(source, assets=None):
        reads.append(Path(source))
        return real(source, assets)

    monkeypatch.setattr(extraction, "extract_assets", counting)
    report = extract_to(assets_of("5kuids", "wozek lxd2"), tmp_path)

    assert reads == [SAMPLES / "5kuids.cdp", SAMPLES / "wozek lxd2.cdp"]
    assert report.saved == 6


def test_the_report_says_what_happened_in_one_line(tmp_path):
    chosen = assets_of("wozek lxd2")
    assert extract_to(chosen, tmp_path).summary == "1 saved"
    assert extract_to(chosen, tmp_path, policy=SavePolicy.SKIP).summary == "0 saved, 1 skipped"


def test_the_files_written_are_listed_in_the_order_the_pack_lists_them(tmp_path):
    chosen = assets_of("5kuids")
    report = extract_to(chosen, tmp_path)
    assert [path.name for path in report.written] == [
        f"{asset.kuid_text.strip('<>').replace(':', ' ')}.cdp" for asset in chosen
    ]
    assert all(path.is_file() for path in report.written)


def test_the_output_folder_is_made_when_it_is_not_there(tmp_path):
    into = tmp_path / "a" / "deeper" / "folder"
    assert extract_to(assets_of("wozek lxd2"), into).saved == 1
    assert into.is_dir()


def test_nothing_asked_for_writes_nothing(tmp_path):
    report = extract_to([], tmp_path)
    assert (report.saved, report.skipped, report.problems) == (0, 0, [])
    assert list(tmp_path.iterdir()) == []


# ---------------------------------------------------------------------------
# a CMPA archive, which is the other kind of file an asset can come from
# ---------------------------------------------------------------------------
def test_an_archive_is_extracted_like_a_pack(tmp_path):
    chosen = read_assets(SAMPLES / "5kuids.cmpa")

    report = extract_to(chosen, tmp_path)

    assert report.saved == 5
    assert report.problems == []
    assert [path.name for path in report.written] == [
        f"{asset.kuid_text.strip('<>').replace(':', ' ')}.cdp" for asset in chosen
    ]


def test_an_archive_and_a_pack_are_extracted_in_one_run(tmp_path):
    """The same five assets twice over, each file read once for its own five.

    Both hold the same kuids, so both ask for the same names: the renaming
    policy is what leaves the archive's copy beside the pack's with a number on
    it rather than over the top of it.
    """
    chosen = read_assets(SAMPLES / "5kuids.cdp") + read_assets(SAMPLES / "5kuids.cmpa")

    report = extract_to(chosen, tmp_path)

    assert report.saved == 10
    assert report.problems == []
    assert len(list(tmp_path.iterdir())) == 10
    assert all(read_assets(path) for path in tmp_path.iterdir())


# ---------------------------------------------------------------------------
# what the files are called
# ---------------------------------------------------------------------------
def test_the_naming_the_style_asks_for_is_the_naming_that_happens(tmp_path):
    style = NameStyle(["username", "build", "KUID"], use_underscores=True)
    extract_to(assets_of("wozek lxd2"), tmp_path, style)
    assert [path.name for path in tmp_path.iterdir()] == [
        "wozek_lxd2_268_1.5_kuid_393457_13.cdp"
    ]


def test_two_assets_never_end_up_written_over_each_others_name(tmp_path):
    """Naming by a part that is the same for both still leaves two files."""
    style = NameStyle(["username"])
    chosen = assets_of("5kuids")
    for asset in chosen:
        asset.username = "the same thing"
    report = extract_to(chosen, tmp_path, style)

    assert report.saved == len(chosen)
    assert len(list(tmp_path.iterdir())) == len(chosen)


# ---------------------------------------------------------------------------
# a file is already there
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "policy,count",
    [(SavePolicy.RENAME, 2), (SavePolicy.SKIP, 1), (SavePolicy.OVERWRITE, 1)],
    ids=["rename", "skip", "overwrite"],
)
def test_what_happens_to_a_file_that_is_already_there(tmp_path, policy, count):
    chosen = assets_of("wozek lxd2")
    extract_to(chosen, tmp_path, policy=policy)
    report = extract_to(chosen, tmp_path, policy=policy)

    assert len(list(tmp_path.iterdir())) == count
    if policy is SavePolicy.SKIP:
        assert (report.saved, report.skipped) == (0, 1)
    else:
        assert report.saved == 1


def test_a_numbered_file_takes_the_first_number_that_is_free(tmp_path):
    chosen = assets_of("wozek lxd2")
    for _ in range(3):
        extract_to(chosen, tmp_path)
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "kuid 393457 13 (1).cdp",
        "kuid 393457 13 (2).cdp",
        "kuid 393457 13.cdp",
    ]


def test_a_skipped_asset_is_counted_and_not_written(tmp_path):
    chosen = assets_of("5kuids")
    extract_to(chosen, tmp_path)
    report = extract_to(chosen, tmp_path, policy=SavePolicy.SKIP)
    assert report.saved == 0
    assert report.skipped == len(chosen)
    assert report.written == []


# ---------------------------------------------------------------------------
# what a person was asked about, and answered, before the run started
# ---------------------------------------------------------------------------
def test_a_file_somebody_agreed_to_replace_is_replaced(tmp_path):
    taken = tmp_path / "kuid 393457 13.cdp"
    taken.write_bytes(b"old bytes")

    report = extract_to(
        assets_of("wozek lxd2"), tmp_path, answers={target_path(taken): SavePolicy.OVERWRITE}
    )

    assert (report.saved, report.skipped) == (1, 0)
    assert read_assets(taken)[0].kuid_text == "<kuid:393457:13>"


def test_a_file_somebody_declined_to_replace_is_left_alone(tmp_path):
    taken = tmp_path / "kuid 393457 13.cdp"
    taken.write_bytes(b"old bytes")

    report = extract_to(
        assets_of("wozek lxd2"), tmp_path, answers={target_path(taken): SavePolicy.SKIP}
    )

    assert (report.saved, report.skipped) == (0, 1)
    assert taken.read_bytes() == b"old bytes"
    assert list(tmp_path.iterdir()) == [taken], "and no numbered copy beside it"


def test_an_answer_covers_one_asset_and_not_the_next_one_wanting_the_same_name(tmp_path):
    """One asset out of two files, into a folder that already holds that name.

    The file standing there was asked about, and agreed to: the second asset
    that wants the same name is a question nobody has answered, and the answer
    to a question nobody asked is the one that keeps both files.
    """
    chosen = read_assets(SAMPLES / "5kuids.cdp")[:1] + read_assets(SAMPLES / "5kuids.cmpa")[:1]
    taken = tmp_path / "kuid 303030 10091.cdp"
    taken.write_bytes(b"old bytes")

    extract_to(chosen, tmp_path, answers={target_path(taken): SavePolicy.OVERWRITE})

    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "kuid 303030 10091 (1).cdp",
        "kuid 303030 10091.cdp",
    ]
    assert read_assets(taken)[0].kuid_text == "<kuid:303030:10091>"


# ---------------------------------------------------------------------------
# how a run reports itself, and how it is stopped
# ---------------------------------------------------------------------------
def test_progress_is_told_after_every_asset(tmp_path):
    chosen = assets_of("5kuids")
    seen: list[tuple[int, int]] = []
    extract_to(chosen, tmp_path, progress=lambda done, total: seen.append((done, total)))

    total = len(chosen)
    assert seen == [(n, total) for n in range(1, total + 1)]


def test_a_run_that_is_asked_to_stop_leaves_what_it_wrote(tmp_path):
    chosen = assets_of("5kuids")

    def after_two_files() -> bool:
        return len(list(tmp_path.iterdir())) >= 2

    report = extract_to(chosen, tmp_path, stop=after_two_files)
    assert report.saved == 2
    assert len(list(tmp_path.iterdir())) == 2
    assert report.summary == "2 saved"


def test_stopped_before_it_starts_writes_nothing(tmp_path):
    report = extract_to(assets_of("5kuids"), tmp_path, stop=lambda: True)
    assert report.saved == 0
    assert list(tmp_path.iterdir()) == []


# ---------------------------------------------------------------------------
# when something cannot be written
# ---------------------------------------------------------------------------
def test_a_pack_that_cannot_be_read_is_a_problem_not_a_crash(tmp_path):
    missing = Asset(kuid=Kuid("<kuid:1:2>"), source=tmp_path / "gone.cdp")
    report = extract_to([missing], tmp_path)

    assert report.saved == 0
    assert len(report.problems) == 1
    assert "gone.cdp" in report.problems[0][1]
    assert report.summary == "0 saved, 1 failed"


def test_a_file_that_cannot_be_written_is_reported_and_the_run_carries_on(tmp_path, monkeypatch):
    from cdpexplorer import extraction

    real = extraction.write_asset

    def refusing(data, target, policy=SavePolicy.RENAME):
        if "10091" in str(target):
            raise OSError("the disk is not having it")
        return real(data, target, policy)

    monkeypatch.setattr(extraction, "write_asset", refusing)
    report = extract_to(assets_of("5kuids"), tmp_path)

    assert report.saved == 4
    assert len(report.problems) == 1
    assert "<kuid:303030:10091>" in report.problems[0][1]
    assert "the disk is not having it" in report.problems[0][1]


# ---------------------------------------------------------------------------
# the report on its own
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "report,wanted",
    [
        (ExtractionReport(), "0 saved"),
        (ExtractionReport(saved=3), "3 saved"),
        (ExtractionReport(saved=3, skipped=1), "3 saved, 1 skipped"),
        (ExtractionReport(saved=1, problems=[(Asset(), "why")]), "1 saved, 1 failed"),
        (ExtractionReport(skipped=2, problems=[(Asset(), "why"), (Asset(), "how")]),
         "0 saved, 2 skipped, 2 failed"),
    ],
)
def test_a_summary_says_only_what_happened(report, wanted):
    assert report.summary == wanted

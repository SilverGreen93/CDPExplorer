"""The command line: list a CDP pack or a CMPA archive, and take its assets out of it.

Everything the window can do with a pack, in one line, for the cases where a
line is shorter than a window: checking what is in a pack, handing a listing to
another program, pulling a hundred assets out of a download folder.

The outputs each have a home of their own:

    assets      the assets, one CDP file each, into ``--output`` (default: the
                folder the pack itself is in)
    --details   the listing as CSV: into the file named, to stdout with no name
                or ``-``, and left out entirely with the switch off or ``none``
    --kuids     the kuid list, same three answers
    --list      the asset list - one line per asset, its kuid then its name, as
                the window's Export Asset list writes it - same three answers,
                but skipped until the switch is given

so ``CDPExplorerCLI test.cdp --details out.csv --kuids kuids.txt`` leaves stdout
empty while ``CDPExplorerCLI test.cdp --details`` hands the CSV down a pipe, and
``CDPExplorerCLI test.cdp -n --list`` says what is in the pack by name.
What was read and written is reported on stderr, never on stdout, so stdout
stays exactly the data that was asked for.

Exit status is 0 when the pack was read and everything asked for was written,
and 1 when the pack could not be read or an asset could not be written.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .asset import Asset
from .chump import ChumpError, SavePolicy, read_assets
from .export import asset_list_text, csv_text, kuid_list_text, write_listing
from .extraction import extract_to
from .filenames import NameStyle
from .settings import PART_CHOICES

#: what the switches name an asset by, when they are not told otherwise
DEFAULT_NAME_PARTS = ["KUID"]


def main(argv: list[str] | None = None) -> int:
    """Run one command. Returns the process exit code."""
    parser = _parser()
    args = parser.parse_args(argv)

    if args.version:
        print(f"CDP Explorer {__version__}")
        return 0
    if not args.cdp:
        parser.print_help()
        return 1

    # Checked before anything is read, so a mistyped part is reported even when
    # the switches ask for no extraction at all.
    try:
        style = _style(args)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    try:
        assets = read_assets(args.cdp)
    except ChumpError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    source = Path(args.cdp)
    problems = 0

    if not args.quiet:
        print(f"{len(assets)} assets read from {source.name}.", file=sys.stderr)

    # The listings come first: they are the cheap answer, and printing them
    # before a long extraction keeps them readable at the top of the screen.
    # The asset list is the one switch of the three that stays out of the way
    # until it is asked for, because it is the odd one out in shape - one line
    # per asset, kuid then name - and a run that only wants the pack unpacked
    # should not find a page of names on stdout.
    problems += _send_listing(csv_text(assets), args.details, "listing", args.quiet)
    problems += _send_listing(kuid_list_text(assets), args.kuids, "kuid list", args.quiet)
    problems += _send_listing(
        asset_list_text(assets), args.asset_list, "asset list", args.quiet
    )

    if not args.no_extract:
        problems += _extract(assets, source, args, style)

    return 1 if problems else 0


def _parser() -> argparse.ArgumentParser:
    """The switches, with the defaults the plan for this program asks for."""
    parser = argparse.ArgumentParser(
        prog="CDPExplorerCLI",
        description=(
            "List the assets of a Trainz CDP pack or CMPA archive, "
            "and extract them as their own CDP files."
        ),
        epilog=(
            "example: CDPExplorerCLI test.cdp --output D:\\temp "
            "--details D:\\temp\\test.csv --kuids D:\\temp\\kuid_list.txt"
        ),
    )
    parser.add_argument(
        "cdp", nargs="?", help="the .cdp, .cdp2, .chump or .cmpa file to open"
    )
    parser.add_argument(
        "-o",
        "--output",
        metavar="DIR",
        help="where to write the extracted assets (default: the folder the CDP file is in)",
    )
    parser.add_argument(
        "-d",
        "--details",
        nargs="?",
        const="",
        metavar="CSV",
        help="write the listing as a CSV file here; with no name or '-' it goes to "
        "stdout, and 'none' skips it",
    )
    parser.add_argument(
        "-k",
        "--kuids",
        nargs="?",
        const="",
        metavar="TXT",
        help="write the kuid list here; with no name or '-' it goes to stdout, "
        "and 'none' skips it",
    )
    parser.add_argument(
        "-l",
        "--list",
        dest="asset_list",
        nargs="?",
        const="",
        default="none",
        metavar="TXT",
        help="write the asset list - one line per asset, its kuid then its "
        "name - here; with no name or '-' it goes to stdout, and 'none' skips "
        "it (default: skipped)",
    )
    parser.add_argument(
        "-n",
        "--no-extract",
        action="store_true",
        help="only list the pack, and write no asset files",
    )
    parser.add_argument(
        "--name-parts",
        metavar="PARTS",
        help="comma separated parts of an extracted file's name, chosen from "
        + ", ".join(PART_CHOICES)
        + f" (default: {DEFAULT_NAME_PARTS[0]})",
    )
    parser.add_argument(
        "--underscores",
        action="store_true",
        help="join the name parts with underscores instead of spaces",
    )
    parser.add_argument(
        "--kuid2",
        action="store_true",
        help="name an asset by its kuid2 form, which carries the version too",
    )
    parser.add_argument(
        "--on-existing",
        choices=[policy.value for policy in SavePolicy],
        default=SavePolicy.RENAME.value,
        help="what to do when a file of that name is already there (default: rename)",
    )
    parser.add_argument("-q", "--quiet", action="store_true", help="say nothing on stderr")
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="name every file that was written"
    )
    parser.add_argument("-V", "--version", action="store_true", help="print the version and stop")
    return parser


def _send_listing(text: str, destination: str | None, what: str, quiet: bool) -> int:
    """Send one listing where it was asked to go.

    Three answers, in the order a person reaches for them: a name writes the
    file, ``-`` or nothing at all writes stdout, and ``none`` skips that listing
    - which is how "just the kuid list, please" is said without the CSV turning
    up on stdout beside it.

    Returns 1 when a file could not be written, 0 otherwise.
    """
    if destination and destination.strip().lower() == "none":
        return 0
    if not destination or destination.strip() == "-":
        # the text keeps whatever line ending it already has, so a listing that
        # ends its last line does not print a blank one after itself
        sys.stdout.write(text if text.endswith("\n") else text + "\n")
        return 0
    try:
        write_listing(destination, text)
    except OSError as exc:
        print(f"Could not write the {what} to {destination}: {exc}", file=sys.stderr)
        return 1
    if not quiet:
        print(f"Wrote the {what} to {destination}.", file=sys.stderr)
    return 0


def _extract(assets: list[Asset], source: Path, args: argparse.Namespace, style: NameStyle) -> int:
    """Write one CDP file per asset, and say what happened."""
    directory = Path(args.output) if args.output else source.parent
    progress = None if args.quiet else _progress_writer()
    report = extract_to(
        assets, directory, style, policy=SavePolicy.parse(args.on_existing), progress=progress
    )

    if not args.quiet:
        sys.stderr.write("\n")
        print(f"{report.summary} in {directory}.", file=sys.stderr)
    if args.verbose:
        for path in report.written:
            print(f"  {path}", file=sys.stderr)
    for _, message in report.problems:
        print(message, file=sys.stderr)
    return 1 if report.problems else 0


def _progress_writer():
    """A running count on stderr: ``37 of 120``, rewritten in place.

    Stderr is where this goes, because stdout belongs to a listing when one is
    being piped, and a pipe handed progress dots in it is a broken pipe.
    """

    def progress(done: int, total: int) -> None:
        sys.stderr.write(f"\r{done} of {total}")
        sys.stderr.flush()

    return progress


def _style(args: argparse.Namespace) -> NameStyle:
    """The naming the switches ask for, with the settings file left out.

    A tool run from a script should not change its answers because of a file
    somebody edited in the GUI, so the command line says what it means.
    """
    if args.name_parts:
        wanted = [part.strip() for part in args.name_parts.split(",")]
        bad = [part for part in wanted if part and part not in PART_CHOICES]
        if bad:
            raise ValueError(
                "Unknown name part " + ", ".join(repr(part) for part in bad)
                + ". Choose from: " + ", ".join(PART_CHOICES) + "."
            )
        parts = [part for part in wanted if part] or list(DEFAULT_NAME_PARTS)
    else:
        parts = list(DEFAULT_NAME_PARTS)
    return NameStyle(parts[:3], args.underscores, args.kuid2)


if __name__ == "__main__":
    sys.exit(main())

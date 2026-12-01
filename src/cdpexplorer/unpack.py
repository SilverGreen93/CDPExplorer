"""Taking an asset's files out of a pack, instead of the asset out of the pack.

:mod:`cdpexplorer.extraction` answers one question - "give me this asset as a
pack of its own", which is the shape the game reads back.  This answers the
other one: "give me the files", the textures, meshes, scripts and sounds an
asset carries, as ordinary files in ordinary folders.  Both start from the same
handful of steps, and both are the same run of writes: group the assets by the
pack they came from, so a pack is read once however many are taken out of it;
name each asset's destination the way it was asked to be named; and write,
keeping or replacing whatever is already there.

Each asset's files go into a folder of their own, under the name the settings
name an extracted asset by - the same pattern, the same placeholders, minus the
``.cdp`` ending, because a folder is not a pack.  The pack an asset was read out
of is deliberately not part of that name: the same asset unpacked from a pack
and from an archive lands in the same folder, which is what makes unpacking a
folder full of downloads something a person can read afterwards.  Inside that
folder the asset's own folders are made again, so an asset that keeps its meshes
under ``lxd2_shadow`` still has them there.  A run that was asked for one of
those folders instead - the click of a branch under a kuid - writes the folder it
named straight into the chosen folder, with everything under it: a second layer
named after an asset nobody picked out would just be in the way.

Asking a person about a file that is already there is not one of these steps:
a caller that can ask, asks first and hands the answers in as ``answers``, and a
caller that cannot says what to do with its ``policy``.  Nothing here knows
about windows or terminals: :func:`unpack_to` reports through ``progress`` and
``stop``, the same two callables :func:`~cdpexplorer.extraction.extract_to`
uses, which is what lets the window drive it from a thread.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .asset import Asset
from .chump import ChumpError, SavePolicy, asset_contents
from .filenames import NameStyle, export_name
from .lzss import LzssError, decode_blob

__all__ = [
    "UnpackReport",
    "UnpackRequest",
    "asset_folder",
    "in_scope",
    "inside",
    "planned_files",
    "unpack_file",
    "unpack_to",
    "write_file",
    "write_root",
]


@dataclass
class UnpackRequest:
    """One asset's files, or part of them, as one run was asked for them.

    A run over an asset, a pack or the whole listing asks for everything the
    asset carries.  A run asked about one of the files or folders shown under an
    asset asks for that part alone, and says so in :attr:`within`.
    """

    asset: Asset
    #: a file or folder inside the asset, spelled the way the pack lists it -
    #: ``lxd2_shadow/black.tga`` for a file, ``lxd2_shadow`` for a folder and
    #: everything under it.  Empty means everything the asset carries.
    within: str = ""


def in_scope(path: str, within: str) -> bool:
    """Whether ``path`` is what was asked for, or sits under it."""
    if not within:
        return True
    wanted = within.rstrip("/")
    return path == wanted or path.startswith(wanted + "/")


@dataclass
class UnpackReport:
    """What an unpacking did, in the numbers a status bar or a terminal shows."""

    #: files written, whether under their own name or a numbered one
    saved: int = 0
    #: files not written: they were already there and were left alone
    skipped: int = 0
    #: what went wrong, one line per file or asset: ``(asset, message)``
    problems: list[tuple[Asset, str]] = field(default_factory=list)
    #: the files that were written, in the order they were written
    written: list[Path] = field(default_factory=list)
    #: whether the run was stopped before it was through what it was given
    stopped: bool = False

    @property
    def summary(self) -> str:
        """One line saying what happened."""
        parts = [f"{self.saved} file{'' if self.saved == 1 else 's'} saved"]
        if self.skipped:
            parts.append(f"{self.skipped} skipped")
        if self.problems:
            parts.append(f"{len(self.problems)} failed")
        return ", ".join(parts)


def asset_folder(asset: Asset, directory: str | Path, style: NameStyle | None = None) -> Path:
    """The folder one asset's files go into when they are unpacked into ``directory``.

    :func:`cdpexplorer.filenames.export_name` already leaves the ``.cdp`` ending
    off - the extraction module's own writer adds it back, and there is nothing
    to add here - so a folder is named by exactly the same pattern as a pack is,
    which is what makes the two answers agree about one asset.
    """
    return export_name(asset, directory, style or NameStyle())


def inside(folder: Path, path: str) -> Path:
    """One of an asset's file paths, hung under ``folder``.

    The pack spells the path with forward slashes whatever system it came from,
    so it is taken apart and put back with this system's separator rather than
    written as one string a Windows path would read as a name with slashes in it.
    """
    return folder.joinpath(*path.split("/"))


def write_root(request: UnpackRequest, directory: str | Path, style: NameStyle | None = None) -> Path:
    """The folder one request's files hang under, inside ``directory``.

    A whole asset gets a folder of its own, named by the pattern the settings
    name an extracted asset by: that is what keeps fifty unpacked assets apart in
    one folder, and what makes the two answers - extracting an asset and unpacking
    it - agree about where one asset's things are.

    A request that named one of the asset's own files or folders gets no folder
    of its own.  The clicked folder is the thing that was asked for, and it is
    written as it stands, with its own name and everything under it, straight into
    ``directory``: unpacking ``lxd2_shadow`` gives ``lxd2_shadow/black.tga`` under
    the chosen folder rather than that folder buried inside a second layer named
    after an asset nobody picked out.
    """
    return Path(directory) if request.within else asset_folder(request.asset, directory, style)


def planned_files(
    requests: list[UnpackRequest], directory: str | Path, style: NameStyle | None = None
) -> list[Path]:
    """Where every file of these requests would be written, in the order the packs list them.

    The listing already knows the name of every file inside every asset, so this
    answers without opening a pack - which is what lets the window ask about the
    files that are already there before a byte of the run has been read.  The
    names come from :func:`write_root`, which is where a run is decided about in
    the same terms the write itself uses.
    """
    style = style or NameStyle()
    return [
        inside(write_root(request, directory, style), path)
        for request in requests
        for path in request.asset.contents
        if in_scope(path, request.within)
    ]


def unpack_to(
    requests: list[UnpackRequest] | list[Asset],
    directory: str | Path,
    style: NameStyle | None = None,
    policy: SavePolicy = SavePolicy.RENAME,
    answers: dict[Path, SavePolicy] | None = None,
    progress: Callable[[int, int], None] | None = None,
    stop: Callable[[], bool] | None = None,
) -> UnpackReport:
    """Write the files of these assets into ``directory``, one folder per asset.

    A request that named one of an asset's files or folders writes that part as
    it stands under ``directory`` instead, without a folder named for the asset
    above it: see :func:`write_root`.

    :param requests: what to unpack - :class:`UnpackRequest` entries, or plain
        assets, which are the same thing with nothing left out of them.
    :param style: how to name each asset's folder; the default is the kuid alone.
    :param policy: what to do when a file is already there and nobody has been
        asked about it.
    :param answers: what a person said about the files that were already there,
        as ``{file: SavePolicy.OVERWRITE}`` for the ones to replace and
        ``SavePolicy.SKIP`` for the ones to leave alone.  Those files are the ones
        :func:`planned_files` names.  An answer is spent on the file it was asked
        for: a second file wanting the same name falls back to ``policy``, which
        keeps both.
    :param progress: called as ``progress(done, total)`` after each file, so the
        bar counts files rather than assets: one asset can hold a thousand.
    :param stop: called before each file; when it says True the run ends early,
        with the files already written left where they are, and the report says
        so in :attr:`UnpackReport.stopped`.
    """
    asked_for = [request if isinstance(request, UnpackRequest) else UnpackRequest(request)
                 for request in requests]
    style = style or NameStyle()
    report = UnpackReport()
    where = Path(directory)
    answers_left = dict(answers or {})
    total = len(planned_files(asked_for, where, style))
    done = 0

    def counted(request: UnpackRequest) -> int:
        """How many files this request stands for, damaged or not."""
        return sum(1 for path in request.asset.contents if in_scope(path, request.within))

    def tick() -> None:
        nonlocal done
        done += 1
        if progress:
            progress(done, total)

    by_source: "OrderedDict[Path, list[UnpackRequest]]" = OrderedDict()
    for request in asked_for:
        by_source.setdefault(request.asset.source, []).append(request)

    for source, group in by_source.items():
        if stop and stop():
            break
        try:
            found = asset_contents(source, [request.asset for request in group])
        except ChumpError as exc:
            for request in group:
                report.problems.append((request.asset, f"{request.asset.kuid_text}: {exc}"))
                for _ in range(counted(request)):
                    tick()
            continue

        #: a read that worked answers every asset of the pack, in the order it
        #: was asked, which is what pairs each request with its own contents
        for request, contents in zip(group, found):
            if stop and stop():
                break
            folder = write_root(request, where, style)
            wanted = [
                (path, blob)
                for path, blob in contents.files
                if in_scope(path, request.within)
            ]
            holds = [path for path in contents.folders if in_scope(path, request.within)]
            if wanted or holds:
                folder.mkdir(parents=True, exist_ok=True)
                for path in holds:
                    inside(folder, path).mkdir(parents=True, exist_ok=True)

            for path, blob in wanted:
                if stop and stop():
                    break
                target = inside(folder, path)
                # an answer is spent on the file it was given for: a second file
                # wanting the same name is a question nobody has answered yet,
                # and the safe answer to that one is to keep both files
                chosen = answers_left.pop(target, policy)
                try:
                    data = decode_blob(blob) if contents.compressed else bytes(blob)
                except LzssError as exc:
                    # a file the pack holds wrong is one file's story: the rest of
                    # the asset comes out, and this says which one did not
                    report.problems.append(
                        (request.asset, f"{request.asset.kuid_text}: {path}: {exc}")
                    )
                else:
                    try:
                        written = write_file(data, target, chosen)
                    except OSError as exc:
                        report.problems.append(
                            (request.asset, f"{request.asset.kuid_text}: {path}: {exc}")
                        )
                        written = None
                    if written is None:
                        report.skipped += 1
                    else:
                        report.saved += 1
                        report.written.append(written)
                tick()

    # a run that was asked to stop and still had files in front of it is a
    # stopped run; one that was asked after the last file wrote everything
    report.stopped = done < total and bool(stop and stop())
    return report


def unpack_file(
    request: UnpackRequest,
    destination: str | Path,
    policy: SavePolicy = SavePolicy.RENAME,
) -> Path | None:
    """One file of one asset, written where it was named.

    This is the one case that is not a folder: a person who asked about
    ``black.tga`` and typed a name for it wants that file written there, not a
    folder to choose and a structure to be built inside it.  The name asked for
    is the name written, ending included.

    :raises ChumpError: when the pack cannot be read, or holds no such file.
    :raises LzssError: when that one file is damaged in the pack.
    """
    if not request.within:
        raise ChumpError("say which file to write, and where to write it")
    found = asset_contents(request.asset.source, [request.asset])[0]
    for path, blob in found.files:
        if path == request.within:
            data = decode_blob(blob) if found.compressed else bytes(blob)
            return write_file(data, destination, policy)
    raise ChumpError(f"{request.asset.kuid_text} has no file called {request.within!r}")


def write_file(
    data: bytes,
    path: str | Path,
    policy: SavePolicy = SavePolicy.RENAME,
) -> Path | None:
    """Write one unpacked file to ``path``, following ``policy``.

    The same three answers :func:`cdpexplorer.chump.write_asset` gives: replace
    it, leave it, or write beside it under a numbered name.  A number goes in
    front of the ending rather than at the end of the name, because the files an
    asset carries are named "1.im" and "1-1_a.texture.txt": the last ending is
    the one worth keeping, and the dots before it are part of the name.

    Returns the file that was written, or None when a ``SKIP`` policy left an
    existing file alone.
    """
    base = Path(path)
    target = base
    if target.exists() and policy is not SavePolicy.OVERWRITE:
        if policy is SavePolicy.SKIP:
            return None
        index = 1
        while True:
            target = base.parent / f"{base.stem} ({index}){base.suffix}"
            if not target.exists():
                break
            index += 1
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target

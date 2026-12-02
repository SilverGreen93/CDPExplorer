"""Reader for the Trainz CHUMP container (``.cdp``, ``.cdp2``, ``.chump``).

A CDP file holds its contents as a tree of tags, all little-endian::

    header  "ACS$" | version u32 | reserved u32 | content length u32
    tag     tag length u32 | name length u8 | name | NUL | type u8 | value

A tag length counts everything after itself - the name length byte, the name
and its NUL, the type byte and the value - which for a container is the whole
run of its sub-tags, each of those including their own length field.  The
content length in the header likewise counts only what follows it.  Names and
strings are plain bytes in the file, read here as UTF-8.

    type 00  container   01 int32   02 float32   03 string
    type 04  binary      05 null    0d kuid (8 bytes)

This module only reads what a listing and an extraction need: the assets in
the top-level ``assets`` container, each asset's few listing tags, and the
names of the files and folders inside each asset's ``files`` container.
Everything else deeper in the tree - a mesh-table's contents, the bytes of
each file - is stepped over by length, which is what keeps a large pack file
cheap to open.
Each asset remembers where it lives in the file so it can be written back out
without the file being read again.

:func:`asset_contents` is the one call that does want those bytes: it walks one
asset's ``files`` container and hands back every file and folder inside it,
together with what the asset's ``compression`` tag says about them - LZSS blobs
in a pack, the files themselves in an archive written without compression.
Taking a blob apart is :mod:`cdpexplorer.lzss`'s work, not this module's.

:func:`extract_asset` writes one asset back out as its own CDP file: the same
header, the asset wrapped in an ``assets`` container, and the closing tags a
pack needs (``contents-table``, an empty ``kuid-table`` and
``obsolete-table``, ``kind "archive"``, ``package-version`` and
``username``), written as the game writes them.  :func:`pack_assets` puts
several assets in one pack instead: the same closing tags, and a
``contents-table`` that names every asset the pack holds.

A ``.cdp2`` - the name Trainz Classics gives a pack it downloads - is no
different container: it starts with ``ACS$`` and holds the same tags, so it is
read here exactly as a ``.cdp`` is.  Nothing in this module asks what the file
is called.

A file that starts with ``crak`` instead is a CMPA archive: a header, then one
CHUMP document per asset, each with its own record header in front of it.  That
is read by :mod:`cdpexplorer.cmpa`, which asks this module to read an asset's
tags, to write the container tag a pack names an asset by, and to wrap an asset
back up as a CDP - a CMPA holds the same asset containers, just not inside one
big document.  The first four bytes say which kind a file is, so a ``.cmpa``
named ``.cdp`` is still read as the archive it is, and the other way round.
"""

from __future__ import annotations

import struct
from collections import OrderedDict
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from .asset import Asset
from .kuid import KUID_BYTES, Kuid

__all__ = [
    "CHUMP_MAGIC",
    "CMPA_MAGIC",
    "AssetContents",
    "ChumpError",
    "SavePolicy",
    "asset_container",
    "asset_contents",
    "extract_asset",
    "extract_assets",
    "pack_asset",
    "pack_assets",
    "read_assets",
    "read_assets_from",
    "read_asset_contents",
    "read_asset_tags",
    "target_path",
    "write_asset",
]

#: every chump file starts with these four bytes
CHUMP_MAGIC = b"ACS$"
#: a CMPA archive starts with these four instead: a run of chump documents,
#: one per asset, rather than one document holding every asset
CMPA_MAGIC = b"crak"
#: signature, version, reserved and content length
HEADER_SIZE = 16

CONTAINER = 0x00
INT32 = 0x01
FLOAT32 = 0x02
STRING = 0x03
BINARY = 0x04
NULL = 0x05
KUID = 0x0D

_TEXT_ENCODING = "utf-8"

#: an asset's own container header in a written-out CDP: 4 length + 1 name
#: length + "assets" + NUL + 1 type byte
_ASSETS_HEADER_SIZE = 13


class ChumpError(ValueError):
    """Raised for anything that is not a readable CDP file."""


class SavePolicy(Enum):
    """What to do when an extracted asset's file is already there.

    The command line is told which one to use, with ``--on-existing``.  The
    window has no standing answer: it asks about each file that is already
    there, just before it writes, and hands the answers along.
    """

    RENAME = "rename"
    OVERWRITE = "overwrite"
    SKIP = "skip"

    @classmethod
    def parse(cls, name: str) -> "SavePolicy":
        """The policy a switch names, defaulting to renaming."""
        try:
            return cls(str(name).strip().lower())
        except ValueError:
            return cls.RENAME


class _Reader:
    """A position-tracked window over the bytes of one CDP file.

    The file is named here rather than at the places that complain, so that
    every complaint about a pack says which pack it is about: several are open
    at once, and a message that only says "the file" is no use then.
    """

    def __init__(self, data: bytes, source: Path) -> None:
        self.data = data
        self.source = source
        self.position = 0

    def read(self, count: int, what: str = "data") -> bytes:
        if count < 0 or self.position + count > len(self.data):
            raise ChumpError(
                f"{self.source}: the file ends at byte {len(self.data)}, "
                f"where {what} was expected"
            )
        chunk = self.data[self.position:self.position + count]
        self.position += count
        return chunk

    def read_u8(self, what: str = "a byte") -> int:
        return self.read(1, what)[0]

    def read_u32(self, what: str = "a length") -> int:
        return struct.unpack("<I", self.read(4, what))[0]

    def seek(self, offset: int) -> None:
        if not 0 <= offset <= len(self.data):
            raise ChumpError(
                f"{self.source}: cannot go to byte {offset}, past the end of the file"
            )
        self.position = offset


@dataclass
class _Tag:
    """One tag's header: where it began, and what follows its type byte."""

    name: str
    tag_type: int
    #: everything the length field counts: name, NUL, type byte and value
    length: int
    #: the byte the tag began at, its length field included
    offset: int

    @property
    def end(self) -> int:
        """The byte just past this tag, length field included."""
        return self.offset + 4 + self.length

    @property
    def payload_size(self) -> int:
        """Bytes after the type byte: the value, or a container's sub-tags.

        Everything the length field counts except the name length byte, the
        name and its NUL, and the type byte.
        """
        return self.length - 1 - (len(self.name.encode(_TEXT_ENCODING)) + 1) - 1


def _read_header(reader: _Reader) -> bytes:
    """Check the signature and return the file's first twelve bytes.

    Those twelve - signature, version and reserved words - are copied into
    every asset written out, so an extracted asset keeps the version of the
    pack it came from.
    """
    reader.seek(0)
    magic = reader.read(4, "the file signature")
    if magic != CHUMP_MAGIC:
        raise ChumpError(f"{reader.source} is not a CDP file (it starts with {magic!r})")
    return magic + reader.read(8, "the version and reserved words")


def _read_tag(reader: _Reader) -> _Tag:
    """Read the next tag header, leaving the reader at its value."""
    offset = reader.position
    length = reader.read_u32("a tag length")
    name_size = reader.read_u8("a tag name length")
    if name_size == 0 or name_size + 2 > length:
        raise ChumpError(
            f"{reader.source}: the tag at byte {offset} says it is {length} bytes long"
        )
    name = reader.read(name_size - 1, "a tag name").decode(_TEXT_ENCODING, "replace")
    reader.read_u8("the end of a tag name")  # NUL
    tag_type = reader.read_u8("a tag type")
    return _Tag(name, tag_type, length, offset)


def read_assets(path: str | Path) -> list[Asset]:
    """Every asset in a CDP file or a CMPA archive, in the order it lists them.

    The file is read for what its first bytes are, not for what it is called,
    so a pack named ``.cdp2`` is answered the same as one named ``.cdp``, and an
    archive named ``.cdp`` is answered as the archive it is.

    :raises ChumpError: when the file cannot be read, is neither a CDP file nor
        a CMPA archive, or its tags do not add up.
    """
    source = Path(path)
    return read_assets_from(_read_file(source), source)


def read_assets_from(data: bytes, source: Path | None = None) -> list[Asset]:
    """The assets of a CDP file or a CMPA archive already held in memory.

    ``source`` names the file the assets came from, for the listing and for a
    message when the tags do not add up; the bytes are read whether or not it
    is given.
    """
    origin = source or Path("(memory)")
    if _is_cmpa(data):
        return _cmpa().read_assets_from(data, origin)
    return _read_chump_assets(data, origin)


def _read_chump_assets(data: bytes, origin: Path) -> list[Asset]:
    """The assets of one chump document: a CDP pack, or a loose chump block."""
    reader = _Reader(data, origin)
    _read_header(reader)
    content_length = reader.read_u32("the content length")
    end = min(reader.position + content_length, len(data))

    assets: list[Asset] = []
    while reader.position < end:
        tag = _read_tag(reader)
        if tag.name == "assets" and tag.tag_type == CONTAINER:
            _read_asset_children(reader, tag.end, origin, assets)
        reader.seek(tag.end)
    return assets


def _is_cmpa(data: bytes) -> bool:
    """Whether these bytes are a CMPA archive rather than one chump document."""
    return data[: len(CMPA_MAGIC)] == CMPA_MAGIC


def _cmpa():
    """The CMPA reader, asked for by name the first time an archive turns up.

    An archive is read with this module's own tag reader, so the two modules
    need each other; reaching for it here rather than at the top of the file is
    what keeps that circle from mattering.
    """
    from . import cmpa

    return cmpa


def _read_file(source: Path) -> bytes:
    try:
        return source.read_bytes()
    except OSError as exc:
        raise ChumpError(f"{source} could not be read: {exc}") from exc


def read_asset_tags(
    data: bytes, source: Path, begin: int, end: int, container_name: str
) -> Asset:
    """One asset, read from the tags held between ``begin`` and ``end``.

    Those tags are the children of an asset's container in a CDP pack, and the
    whole top level of a CMPA record's chump document: the same tags either
    way, written with and without a container named after the kuid around them.
    ``container_name`` is what the asset is called by, which a CMPA record
    keeps in its own header rather than in a tag.
    """
    reader = _Reader(data, source)
    reader.seek(begin)
    asset = Asset(source=source, container_name=container_name)
    _read_asset_tags(reader, end, asset)
    return asset


def _read_asset_children(reader: _Reader, end: int, source: Path, assets: list[Asset]) -> None:
    """Read the children of the top-level ``assets`` container.

    Each child is one asset's container, named after its kuid.  Its listing
    tags are read; everything deeper in the asset is stepped over.
    """
    while reader.position < end:
        tag = _read_tag(reader)
        asset = Asset(source=source, container_name=tag.name)
        asset.tag_offset = tag.offset
        asset.tag_size = tag.end - tag.offset
        _read_asset_tags(reader, tag.end, asset)
        reader.seek(tag.end)
        assets.append(asset)


def _read_asset_tags(reader: _Reader, end: int, asset: Asset) -> None:
    """Read the tags of one asset, keeping the few a listing shows."""
    while reader.position < end:
        tag = _read_tag(reader)
        payload = tag.payload_size

        if tag.tag_type == CONTAINER:
            # an asset's own config is what is being listed: a mesh-table is
            # stepped over whole, but the names inside a "files" container
            # are the asset's own files and folders, worth keeping
            if tag.name == "files":
                _read_file_names(reader, tag.end, "", asset.contents)
        elif tag.tag_type == INT32:
            # a legacy asset writes its kuid as a bare int32, with the user
            # part left out because in those it was always -1
            if tag.name == "kuid":
                asset.kuid.set_user_id(-1)
                asset.kuid.set_content_id(struct.unpack("<i", reader.read(4, "a kuid"))[0])
            elif tag.name == "trainz-build":
                # some files write the build as an int rather than a float
                asset.set_trainz_build(struct.unpack("<i", reader.read(4, "a build number"))[0])
        elif tag.tag_type == FLOAT32:
            if tag.name == "trainz-build":
                # a build written with a comma instead of a point comes out as
                # a run of floats; the first is the build
                asset.set_trainz_build(struct.unpack("<f", reader.read(4, "a build number"))[0])
        elif tag.tag_type == STRING:
            text = ""
            if payload >= 1:  # a tag with no room for a NUL is a tag with no string
                text = reader.read(payload - 1, "a string").decode(_TEXT_ENCODING, "replace")
                reader.read_u8("the end of a string")
            _apply_text_tag(tag.name, text, asset)
        elif tag.tag_type == KUID:
            if tag.name == "kuid":
                asset.kuid.set_kuid(reader.read(KUID_BYTES, "a kuid"))
        elif tag.tag_type not in (BINARY, NULL):
            raise ChumpError(
                f"{asset.source}: tag {tag.name!r} at byte {tag.offset} has unknown type {tag.tag_type}"
            )

        reader.seek(tag.end)


def _read_file_names(reader: _Reader, end: int, prefix: str, names: list[str]) -> None:
    """Every file inside one ``files`` container, folders and all.

    Only the names are read: each file's bytes are stepped over by length,
    so listing a big pack stays cheap.  Folders are containers among the
    files, and their names become path parts - ``lxd2_shadow/black.tga``.
    """
    while reader.position < end:
        tag = _read_tag(reader)
        if tag.tag_type == CONTAINER:
            _read_file_names(reader, tag.end, prefix + tag.name + "/", names)
        else:
            names.append(prefix + tag.name)
        reader.seek(tag.end)


@dataclass
class AssetContents:
    """What one asset's ``files`` container holds.

    This is what :meth:`cdpexplorer.asset.Asset.contents` names, with the bytes
    those names stand for: the files themselves and the folders that hold them,
    in the order the pack lists them, which is the order somebody unpacking an
    asset expects to find them in.
    """

    asset: Asset
    #: every file, as ``(path inside the asset, bytes)``.  The bytes are as the
    #: pack stores them: a compressed asset holds one LZSS blob per file, and
    #: :func:`cdpexplorer.lzss.decode_blob` takes the file out of the blob.
    files: list[tuple[str, bytes]] = field(default_factory=list)
    #: every folder inside the asset, "lxd2_shadow" or "sound/cabin", parents
    #: before what is under them, so they can be made in the order they are listed
    folders: list[str] = field(default_factory=list)
    #: whether the asset's ``compression`` tag says "LZSS".  A CMPA record may
    #: say nothing instead, and then its file tags hold the files as they stand.
    compressed: bool = False
    #: the asset's own settings, as a ``config.chump`` of its own: the header of
    #: the document it came from, the length of what is kept, and the asset's
    #: tags.  This is not one of the ``files`` - an asset's config is not listed
    #: among its files, it is the container those files hang under - and it is
    #: what a loose asset folder needs beside the files to be an asset at all.
    #: Only the two tags that say how the files are stored are left out, since
    #: the files come out of them and carry no need for them.
    config: bytes = b""


def read_asset_contents(
    data: bytes, source: Path, begin: int, end: int, asset: Asset, document: int = 0
) -> AssetContents:
    """The files an asset carries, read from the tags held between ``begin`` and ``end``.

    Those are the same tags :func:`read_asset_tags` reads - an asset's own - and
    they are read the same way here: only ``compression`` and ``files`` are of
    any use for the files, and every other tag is stepped over by length.  The
    file bytes are kept as the pack stores them.

    ``document`` is where the chump document those tags belong to starts - at the
    front of a pack, further in for one record of an archive - which is where the
    version written into the asset's ``config.chump`` comes from.
    """
    reader = _Reader(data, source)
    reader.seek(begin)
    contents = AssetContents(asset)
    files_at = 0
    files_end = 0
    #: the asset's own tags, kept exactly as the pack holds them: every tag but
    #: the two that speak for the pack rather than for the asset
    body = bytearray()

    while reader.position < end:
        tag = _read_tag(reader)
        if tag.name == "compression" and tag.tag_type == STRING:
            value = reader.read(tag.end - reader.position, "the compression")
            contents.compressed = value.strip(b"\x00").upper() == b"LZSS"
        elif tag.name == "files" and tag.tag_type == CONTAINER:
            files_at, files_end = reader.position, tag.end
        else:
            body += data[tag.offset:tag.end]
        reader.seek(tag.end)

    if files_at:
        walker = _Reader(data, source)
        walker.seek(files_at)
        _read_file_blobs(walker, files_end, "", contents)
    header = data[document:document + HEADER_SIZE - 4]
    contents.config = header + struct.pack("<I", len(body)) + bytes(body)
    return contents


def _read_file_blobs(reader: _Reader, end: int, prefix: str, contents: AssetContents) -> None:
    """Every file inside one ``files`` container, bytes included, folders and all.

    :func:`_read_file_names` with the value kept: the same walk, so the names a
    listing shows and the bytes an unpacking writes can never disagree.
    """
    while reader.position < end:
        tag = _read_tag(reader)
        if tag.tag_type == CONTAINER:
            contents.folders.append(prefix + tag.name)
            _read_file_blobs(reader, tag.end, prefix + tag.name + "/", contents)
        else:
            value = reader.read(tag.end - reader.position, "a file")
            contents.files.append((prefix + tag.name, value))
        reader.seek(tag.end)


def _apply_text_tag(name: str, text: str, asset: Asset) -> None:
    """Put one of the string tags a listing shows where it belongs."""
    if name == "username":
        asset.username = text
    elif name == "kind":
        asset.kind = text
    elif name in ("category-region", "category-region-0"):
        asset.category_region = text
    elif name in ("category-era", "category-era-0"):
        asset.category_era = text
    elif name == "category-class":
        asset.category_class = text
    elif name == "description":
        asset.description = text
    elif name == "kuid":
        # a legacy asset may write its kuid as text instead of as bytes
        asset.kuid.set_kuid(text)
    elif name == "asset-filename":
        # an asset with no username of its own is known by its file name
        if asset.username == "Untitled":
            asset.username = text
    elif name == "trainz-build":
        asset.set_trainz_build(text)


def extract_asset(
    source: str | Path,
    kuid: Kuid | str | None = None,
    *,
    asset: Asset | None = None,
) -> bytes:
    """One asset of a CDP file or a CMPA archive, on its own, ready to write.

    Pass the :class:`~cdpexplorer.asset.Asset` from :func:`read_assets` to
    write that asset; pass a kuid instead and it is looked up in the file,
    matching the asset's container name first, the way the game finds one.
    Either way what comes back is a CDP pack, an archive's asset included: a
    pack is the shape the game reads back.

    :raises ChumpError: when the file cannot be read or holds no such asset.
    """
    source = Path(source)
    if asset is None:
        if kuid is None:
            raise ChumpError("say which asset to extract, by kuid or with the asset itself")
        wanted = kuid if isinstance(kuid, Kuid) else Kuid(kuid)
        asset = _find_asset(source, wanted)
        if asset is None:
            raise ChumpError(f"asset {wanted.as_string()} is not in {source}")
    else:
        wanted = kuid if isinstance(kuid, Kuid) else (Kuid(kuid) if kuid else asset.kuid)

    data = _read_file(source)
    if _is_cmpa(data):
        # an archive names its asset in the record header rather than in a
        # container tag, and that name is the one the archive is indexed by
        return _cmpa().extract_assets_from(data, source, [asset])[0][1]
    return _pack(source, data, asset, wanted)


def extract_assets(source: str | Path, assets: list[Asset] | None = None) -> list[tuple[Asset, bytes]]:
    """Several assets of one file, each packed as a CDP file of its own.

    The file is read once for all of them, which is what makes extracting a
    whole pack bearable: the assets' bytes are cut out of the same buffer.
    Pass ``assets`` from an earlier :func:`read_assets` to pick which ones; by
    default it is every asset in the file.

    :raises ChumpError: when the file cannot be read or an asset does not
        belong to it.
    """
    source = Path(source)
    data = _read_file(source)
    if _is_cmpa(data):
        return _cmpa().extract_assets_from(data, source, assets)

    if assets is None:
        assets = read_assets_from(data, source)

    return [
        (asset, _pack_with_header(header, span, kuid))
        for asset, (header, span, kuid) in zip(assets, _chump_containers(data, source, assets))
    ]


def pack_assets(assets: list[Asset]) -> bytes:
    """Several assets wrapped together as one CDP pack.

    Where :func:`extract_assets` gives every asset a pack of its own, this gives
    the whole run one pack holding them all: the assets' containers side by side
    inside the ``assets`` container, and a ``contents-table`` naming each of
    them, which is how the game finds them again.

    The assets may come from different files - a run of rows picked out of two
    open packs is one answer - and each of those files is read once for all the
    assets taken out of it.  The version written at the front is the first
    asset's file's, the same version an extracted asset keeps from its own file.

    :raises ChumpError: when nothing was asked for, when a file cannot be read
        or an asset does not belong to it, or when two of the assets use the
        same kuid - a pack that names one kuid twice is a pack the game cannot
        read back, and no half-written file is left behind.
    """
    if not assets:
        raise ChumpError("say which assets to pack")

    by_source: "OrderedDict[Path, list[Asset]]" = OrderedDict()
    for asset in assets:
        by_source.setdefault(Path(asset.source), []).append(asset)

    spans: list[bytes] = []
    kuids: list[Kuid] = []
    seen: set[bytes] = set()
    header = b""
    for source, group in by_source.items():
        data = _read_file(source)
        containers = (
            _cmpa().asset_containers(data, source, group)
            if _is_cmpa(data)
            else _chump_containers(data, source, group)
        )
        for document, span, kuid in containers:
            if kuid.kuid_bytes in seen:
                raise ChumpError(
                    f"{kuid.as_string()} is among the assets twice: a pack holds an asset once"
                )
            seen.add(kuid.kuid_bytes)
            spans.append(span)
            kuids.append(kuid)
            # the first asset's document says what version the pack is written
            # as; a pack assembled out of several files takes the first of them
            header = header or document

    return _document(header, spans, kuids)


def _chump_containers(
    data: bytes, source: Path, assets: list[Asset]
) -> list[tuple[bytes, bytes, Kuid]]:
    """Each asset of a pack already read: the document's twelve leading bytes,
    the asset's own container tag, and its kuid.

    A pack keeps every asset in a container of its own, so the container is cut
    out whole rather than rebuilt, and the header it came out of is handed back
    with it - the version of an extracted asset is the version of its pack.
    """
    reader = _Reader(data, source)
    header = _read_header(reader)
    containers: list[tuple[bytes, bytes, Kuid]] = []
    for asset in assets:
        if asset.source != source:
            raise ChumpError(f"{asset.source} is not {source}")
        containers.append((header, _asset_span(data, source, asset), asset.kuid))
    return containers


def asset_contents(source: str | Path, assets: list[Asset] | None = None) -> list[AssetContents]:
    """The files of one or more assets of a CDP file or a CMPA archive.

    Where :func:`extract_assets` hands over an asset as a pack of its own, this
    hands over what is inside it: every file and folder its ``files`` container
    holds, as the pack stores them.  The file is read once for all of them, for
    the same reason - a run over a hundred assets of one pack reads that pack
    once, not a hundred times.

    Pass ``assets`` from an earlier :func:`read_assets` to pick which ones; by
    default it is every asset in the file.

    :raises ChumpError: when the file cannot be read or an asset does not
        belong to it.
    """
    source = Path(source)
    data = _read_file(source)
    if _is_cmpa(data):
        return _cmpa().asset_contents_from(data, source, assets)
    if assets is None:
        assets = read_assets_from(data, source)

    contents: list[AssetContents] = []
    for asset in assets:
        if asset.source != source:
            raise ChumpError(f"{asset.source} is not {source}")
        begin, end = _asset_tag_span(data, source, asset)
        contents.append(read_asset_contents(data, source, begin, end, asset))
    return contents


def _asset_tag_span(data: bytes, source: Path, asset: Asset) -> tuple[int, int]:
    """Where an asset's own tags begin and end, past its container's header.

    A pack keeps each asset in a container named after its kuid, so the tags are
    what follows that container's header; :func:`_asset_span` copies the whole
    thing, header included, when an asset is written out as a pack again.
    """
    reader = _Reader(data, source)
    reader.seek(asset.tag_offset)
    tag = _read_tag(reader)
    if tag.tag_type != CONTAINER:
        raise ChumpError(
            f"{source}: {asset.kuid_text} at byte {tag.offset} is not a container"
        )
    return reader.position, tag.end


def _pack(source: Path, data: bytes, asset: Asset, wanted: Kuid) -> bytes:
    """One asset of a file already read, wrapped as a CDP file of its own."""
    reader = _Reader(data, source)
    return _pack_with_header(_read_header(reader), _asset_span(data, source, asset), wanted)


def _tag_header(name: str, tag_type: int, payload_size: int) -> bytes:
    """A tag's length field, its name and its type byte.

    The length counts the name length byte, the name and its NUL, the type byte
    and the value - everything but itself.  The name length byte counts its own
    NUL, which is why it is written +1.
    """
    encoded = name.encode(_TEXT_ENCODING)
    if len(encoded) + 1 > 0xFF:
        raise ChumpError(f"a tag cannot be named {name!r}: too long")
    return (
        struct.pack("<I", 1 + len(encoded) + 1 + 1 + payload_size)
        + bytes((len(encoded) + 1,))
        + encoded
        + b"\x00"
        + bytes((tag_type,))
    )


def _container_tag(name: str, payload: bytes) -> bytes:
    """A container tag holding ``payload``: its sub-tags, length fields included."""
    return _tag_header(name, CONTAINER, len(payload)) + payload


def _kuid_tag(name: str, kuid: Kuid) -> bytes:
    return _tag_header(name, KUID, KUID_BYTES) + kuid.kuid_bytes


def _string_tag(name: str, text: str) -> bytes:
    encoded = text.encode(_TEXT_ENCODING)
    # a string tag counts its NUL as part of its value
    return _tag_header(name, STRING, len(encoded) + 1) + encoded + b"\x00"


def _int_tag(name: str, value: int) -> bytes:
    return _tag_header(name, INT32, 4) + struct.pack("<i", value)


def _trailer(kuids: list[Kuid]) -> bytes:
    """The tags a pack closes with, naming every asset it holds.

    ``contents-table`` is the pack's index: one kuid per asset, named by its
    place in the pack rather than by anything of its own.  An empty
    ``kuid-table`` and ``obsolete-table``, ``kind "archive"``,
    ``package-version`` and ``username "unknown"`` follow, because that is the
    order and the shape the game's own packs are written in - and a pack that
    leaves them out is a pack the game will not load.
    """
    entries = b"".join(
        _kuid_tag(str(place), kuid) for place, kuid in enumerate(kuids)
    )
    return (
        _container_tag("contents-table", entries)
        + _container_tag("kuid-table", b"")
        + _container_tag("obsolete-table", b"")
        + _string_tag("kind", "archive")
        + _int_tag("package-version", 1)
        + _string_tag("username", "unknown")
    )


def pack_asset(header: bytes, container_name: str, payload: bytes, kuid: Kuid) -> bytes:
    """One asset's tags, wrapped in the containers a CDP pack is made of.

    A CDP already holds its assets in a container tag named after the kuid, so
    :func:`extract_assets` copies that tag and wraps what it copied.  A CMPA
    record has no such tag - its asset's tags are the top level of the record's
    chump document - so :func:`asset_container` writes the tag naming the asset
    first and the same wrapping follows.

    ``header`` is the twelve bytes of the chump document the asset came from,
    kept so an extracted asset carries the version of the file it was read out
    of; ``kuid`` is written into the closing ``contents-table``, which is how a
    pack says what it holds.
    """
    return _pack_with_header(header, asset_container(container_name, payload), kuid)


def asset_container(container_name: str, payload: bytes) -> bytes:
    """One asset's tags inside the container tag a pack names them by.

    A pack keeps each asset in a container named after its kuid, so an asset
    read out of a CMPA record - which keeps those tags loose - has the container
    written around them before it goes into a pack, whether that pack holds one
    asset or twenty.
    """
    if len(container_name.encode(_TEXT_ENCODING)) + 1 > 0xFF:
        raise ChumpError(f"an asset container cannot be named {container_name!r}: too long")
    return _container_tag(container_name, payload)


def _pack_with_header(header: bytes, span: bytes, wanted: Kuid) -> bytes:
    """One asset's bytes, wrapped in a header and the closing tags a pack wants."""
    return _document(header, [span], [wanted])


def _document(header: bytes, spans: list[bytes], kuids: list[Kuid]) -> bytes:
    """The assets' containers, a header in front of them and the closing tags behind.

    ``spans`` are whole container tags, each already named after the asset it
    holds, and ``kuids`` says what the pack holds in that same order - the
    ``contents-table`` writes exactly that list.
    """
    body = b"".join(spans)
    trailer = _trailer(kuids)
    total = HEADER_SIZE + _ASSETS_HEADER_SIZE + len(body) + len(trailer)

    out = bytearray(header)
    # the content length counts everything after the length field itself
    out += struct.pack("<I", total - HEADER_SIZE)
    # the "assets" container the assets go in, whose length counts its
    # sub-tags but not its own length field: the closing tags are its
    # siblings, not its children, which is how the game reads a pack back
    out += struct.pack("<I", _ASSETS_HEADER_SIZE - 4 + len(body))
    out += b"\x07assets\x00\x00"
    out += body
    out += trailer
    return bytes(out)


def _asset_span(data: bytes, source: Path, asset: Asset) -> bytes:
    """The bytes of one asset's container, out of the file it came from."""
    span = data[asset.tag_offset:asset.tag_offset + asset.tag_size]
    if len(span) != asset.tag_size:
        raise ChumpError(f"{source}: {asset.kuid_text} is past the end of the file")
    return span


def _find_asset(source: Path, kuid: Kuid) -> Asset | None:
    """The asset a kuid names, its container name matching first.

    A container is named with the kuid written out in text, which is how the
    game itself identifies an asset; the kuid tag inside the asset says the
    same thing, but in a form that can differ in wording while being the same
    bytes, so both are tried.
    """
    assets = read_assets(source)
    for asset in assets:
        if asset.container_name and Kuid(asset.container_name) == kuid:
            return asset
    for asset in assets:
        if asset.kuid == kuid:
            return asset
    return None


def target_path(base_path: str | Path, suffix: str = ".cdp") -> Path:
    """The file an asset named ``base_path`` would be written as.

    :func:`write_asset` adds the ending itself, and a name's parts may hold dots
    of their own - a build number is spelled "2.4" - so the ending is put on
    here rather than swapped in with ``with_suffix()``, which would read
    "wozek_1.5_kuid_393457_13" as ending in ".5_kuid_393457_13".

    Asking a person about a file needs this answer too: the window wants to know
    what an asset is going to be called - and whether it is already there -
    before anything is written.
    """
    base = Path(base_path)
    return base if base.suffix.lower() == suffix.lower() else base.parent / (base.name + suffix)


def write_asset(
    data: bytes,
    base_path: str | Path,
    policy: SavePolicy = SavePolicy.RENAME,
    suffix: str = ".cdp",
) -> Path | None:
    """Write one extracted asset to ``<base_path><suffix>``, following ``policy``.

    ``suffix`` is the ending to write under: ``.cdp`` as usual, ``.cdp2`` when
    the file was asked for under that one, which is the ending the game gives
    the packs it downloads.  Both hold the same container, so only the name
    differs.

    Returns the file that was written, or None when a ``SKIP`` policy left an
    existing file alone.
    """
    base = Path(base_path)
    target = target_path(base, suffix)
    if target.exists() and policy is not SavePolicy.OVERWRITE:
        if policy is SavePolicy.SKIP:
            return None
        index = 1
        while True:
            target = base.parent / f"{base.name} ({index}){suffix}"
            if not target.exists():
                break
            index += 1
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target

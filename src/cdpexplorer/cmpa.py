"""Reader for the CMPA archive (``.cmpa``), the other container this program opens.

A CDP pack is one chump document holding every asset.  A CMPA archive - the
name Content Manager Plus gives a bundle of assets - packages the same assets
the other way round: a short file header, then one chump document per asset
with a 12-byte record header in front of it, and an end record that is nothing
but eight ``FF`` bytes::

    file     "crak" | version u32 | [trainz build f32] | size u32 | archive id u32
    record   kuid u8[8] | end offset u32 | chump document
    end      FF FF FF FF FF FF FF FF

The record header names the asset and says where the next record begins, so the
assets can be walked, or stepped over, without any of them being parsed - which
is what lets an archive of a thousand assets and a gigabyte and a half open at
all.  Listing one costs its record headers and each asset's own tags: the files
an asset carries are stepped over by length, exactly as in a pack.

An asset's tags are the top level of its record's document, where a CDP keeps
them inside a container named after the kuid: the same tags either way, so the
same tag reader reads them (:func:`cdpexplorer.chump.read_asset_tags`), and an
asset taken out of an archive is wrapped back up as a CDP pack
(:func:`cdpexplorer.chump.pack_asset`) - the shape the game reads back.  The
container tag a pack names the asset by is written by
:func:`cdpexplorer.chump.asset_container`, which several assets packed into one
CDP use as well.

Two things a CDP does not do, and an archive reader has to mind:

* the record header writes a kuid the other way round, content id first, which
  is the order :attr:`~cdpexplorer.kuid.Kuid.reversed_bytes` writes; and it is
  that header, not the ``kuid`` tag inside the asset, that the archive indexes
  its assets by, so it is what the listing shows;
* the header's size field says how long the whole file should be, and archives
  in the wild are cut short or half written.  The records are followed until one
  stops making sense, so a download that stopped early still gives up the assets
  that were written; an archive that is whole but whose tags do not add up is an
  error, and says which file it is about.

The format is written up in ``cmpa-format.md``.
"""

from __future__ import annotations

import struct
from pathlib import Path

from .asset import Asset
from .chump import (
    CHUMP_MAGIC,
    CMPA_MAGIC,
    HEADER_SIZE,
    AssetContents,
    ChumpError,
    asset_container,
    pack_asset,
    read_asset_contents,
    read_asset_tags,
)
from .kuid import KUID_BYTES, Kuid

__all__ = [
    "CMPA_END_MARKER",
    "RECORD_HEADER_SIZE",
    "asset_contents_from",
    "asset_containers",
    "extract_assets_from",
    "read_assets_from",
]

#: every archive's records end with this: the null kuid, <kuid:-1:-1>
CMPA_END_MARKER = b"\xff" * KUID_BYTES

#: what stands in front of each record's chump document: the kuid and the
#: offset of the next record
RECORD_HEADER_SIZE = 12

#: where the records begin, by the header version the file says it is written
#: with: version 1 has a trainz build number where version 0 has nothing
_RECORDS_AT = {0: 16, 1: 20}


def read_assets_from(data: bytes, source: Path | None = None) -> list[Asset]:
    """The assets of a CMPA archive already held in memory.

    ``source`` names the file the assets came from, for the listing and for a
    message when the records do not add up.  A file is read and its name kept by
    :func:`cdpexplorer.chump.read_assets`, which is what hands an archive here.
    """
    origin = source or Path("(memory)")
    position, note = _header(data, origin)

    assets: list[Asset] = []
    while position + RECORD_HEADER_SIZE <= len(data):
        record_kuid = data[position:position + KUID_BYTES]
        if record_kuid == CMPA_END_MARKER:
            break
        end = struct.unpack("<I", data[position + KUID_BYTES:position + RECORD_HEADER_SIZE])[0]
        if end <= position or end > len(data):
            # nothing points forward: a run of zeros where the file was
            # allocated but never written, or a record the cut-off download
            # never finished.  What was read up to here is what there is.
            break

        document = position + RECORD_HEADER_SIZE
        _check_document(data, document, origin)
        kuid = _record_kuid(record_kuid)
        container = kuid.as_string()
        payload = document + HEADER_SIZE
        payload_end = min(payload + _content_length(data, document), end)

        asset = read_asset_tags(data, origin, payload, payload_end, container)
        # the archive's index, not the asset's own tag: a legacy asset may
        # write its kuid as a bare number, and then the two do not agree
        asset.kuid = kuid
        asset.file_note = note
        asset.tag_offset = position
        asset.tag_size = end - position
        assets.append(asset)
        position = end
    return assets


def _header(data: bytes, source: Path) -> tuple[int, str]:
    """The byte the records start at, and what the file header says it is.

    Checking the header is half of it: the size field - the length the whole file
    should be - is what lets the game's own reader refuse a truncated download
    outright.  Listing is more useful the other way: the assets that were written
    are still there, and they are walked until the records run out instead.

    The other half is the note, for the tree to write after the file's name: the
    archive version, and on a version 1 header the Trainz build that wrote the
    archive, so ``v1, b3.3``.  A version 1 header is the only one with a build
    field, so a version 0 archive is named by its version alone - what the assets
    inside it were built for is a different number, and one per asset.
    """
    magic = data[:len(CMPA_MAGIC)]
    if magic != CMPA_MAGIC:
        raise ChumpError(f"{source} is not a CMPA file (it starts with {magic!r})")

    version = struct.unpack("<I", _read(data, 4, 8, source, "the archive version"))[0]
    if version not in _RECORDS_AT:
        raise ChumpError(f"{source}: CMPA version {version} is not one this program reads")
    records_at = _RECORDS_AT[version]
    if len(data) < records_at:
        raise ChumpError(
            f"{source}: the file ends at byte {len(data)}, where the archive header was expected"
        )

    note = f"v{version}"
    if version:
        build = struct.unpack("<f", _read(data, 8, 12, source, "the Trainz build"))[0]
        note += f", b{build:.1f}"
    return records_at, note


def _read(data: bytes, begin: int, end: int, source: Path, what: str) -> bytes:
    """A few bytes of the header, or a complaint saying which file ran short."""
    if end > len(data):
        raise ChumpError(
            f"{source}: the file ends at byte {len(data)}, where {what} was expected"
        )
    return data[begin:end]


def _content_length(data: bytes, document: int) -> int:
    """What the record's chump header says its tags run to, length field aside."""
    return struct.unpack("<I", data[document + 12:document + 16])[0]


def _check_document(data: bytes, document: int, source: Path) -> None:
    """Whether the record really has a chump document to read.

    A header that is all zeros, or anything else that is not ``ACS$``, means the
    record is not there at all rather than merely unreadable, which is the point
    where walking the archive stops: the assets before it were written and the
    ones after it were not.
    """
    magic = data[document:document + len(CHUMP_MAGIC)]
    if magic != CHUMP_MAGIC:
        raise ChumpError(
            f"{source}: the record at byte {document} holds no chump document "
            f"(it starts with {magic!r})"
        )


def _record_kuid(record_kuid: bytes) -> Kuid:
    """The kuid a record header names, read back from the order it writes it.

    A CDP stores a kuid as ``UUUVNNNN``; a record header writes the same eight
    bytes as ``NNNNUUUV``, content id first, which is how map and session files
    write one too - see :attr:`~cdpexplorer.kuid.Kuid.reversed_bytes`.
    """
    return Kuid(record_kuid[4:8] + record_kuid[0:4])


def extract_assets_from(
    data: bytes, source: Path, assets: list[Asset] | None = None
) -> list[tuple[Asset, bytes]]:
    """The assets of an archive already in memory, each packed as a CDP file.

    The archive is read once for all of them.  Pass ``assets`` from an earlier
    read to pick which ones; by default it is every asset in the archive.  What
    comes back is a CDP pack per asset, which is the shape the game and this
    program read back: an archive is a way of carrying assets, not a way of
    handing one over.

    :raises ChumpError: when an asset does not belong to this archive.
    """
    if assets is None:
        assets = read_assets_from(data, source)

    packed: list[tuple[Asset, bytes]] = []
    for asset in assets:
        if asset.source != source:
            raise ChumpError(f"{asset.source} is not {source}")
        packed.append((asset, _pack_record(data, source, asset)))
    return packed


def _pack_record(data: bytes, source: Path, asset: Asset) -> bytes:
    """One record of an archive already read, wrapped as a CDP file of its own.

    The asset remembers the whole record - its 12-byte header and the chump
    document that follows - so the document's own twelve leading bytes are kept
    for the new pack's header, the tags inside it are cut out, and
    :func:`cdpexplorer.chump.pack_asset` writes the container tag the archive
    never had around them.
    """
    begin, end = _record_tag_span(data, source, asset)
    document = asset.tag_offset + RECORD_HEADER_SIZE
    return pack_asset(
        data[document:document + 12], asset.container_name, data[begin:end], asset.kuid
    )


def asset_containers(
    data: bytes, source: Path, assets: list[Asset] | None = None
) -> list[tuple[bytes, bytes, Kuid]]:
    """Each asset of an archive already in memory, ready to go into a pack.

    What :func:`cdpexplorer.chump._chump_containers` answers for a pack: the
    twelve leading bytes of the record's own chump document, the asset's tags
    inside the container tag a pack names them by, and the kuid that record
    header holds - the one the archive indexes the asset by, rather than any
    spelling inside the asset itself.
    """
    if assets is None:
        assets = read_assets_from(data, source)

    containers: list[tuple[bytes, bytes, Kuid]] = []
    for asset in assets:
        if asset.source != source:
            raise ChumpError(f"{asset.source} is not {source}")
        begin, end = _record_tag_span(data, source, asset)
        document = asset.tag_offset + RECORD_HEADER_SIZE
        containers.append(
            (
                data[document:document + 12],
                asset_container(asset.container_name, data[begin:end]),
                asset.kuid,
            )
        )
    return containers


def asset_contents_from(
    data: bytes, source: Path, assets: list[Asset] | None = None
) -> list[AssetContents]:
    """The files of an archive's assets, the archive already in memory.

    The same answer :func:`cdpexplorer.chump.asset_contents` gives for a pack:
    a record's asset tags are the top level of its chump document rather than a
    container inside one, and apart from that the files inside them are read
    exactly the same way.  Whether their bytes are LZSS blobs or plain files is
    said by each record's own ``compression`` tag, so one archive can hold both
    kinds and both come back right.
    """
    if assets is None:
        assets = read_assets_from(data, source)

    contents: list[AssetContents] = []
    for asset in assets:
        if asset.source != source:
            raise ChumpError(f"{asset.source} is not {source}")
        begin, end = _record_tag_span(data, source, asset)
        # the record's own chump document, whose header carries the version its
        # config is written back out with
        document = asset.tag_offset + RECORD_HEADER_SIZE
        contents.append(read_asset_contents(data, source, begin, end, asset, document))
    return contents


def _record_tag_span(data: bytes, source: Path, asset: Asset) -> tuple[int, int]:
    """Where one record's asset tags are: inside its chump document.

    Past the record header and the document's own header, and no further than
    the record itself ends - a record cut short by a download that stopped keeps
    the tags that were written and nothing past them.
    """
    document = asset.tag_offset + RECORD_HEADER_SIZE
    end = asset.tag_offset + asset.tag_size
    if document + HEADER_SIZE > end or end > len(data):
        raise ChumpError(f"{source}: {asset.kuid_text} is past the end of the file")
    _check_document(data, document, source)

    begin = document + HEADER_SIZE
    return begin, min(begin + _content_length(data, document), end)

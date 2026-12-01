"""An asset's ``config.chump`` as the text a person can read and edit.

A loose asset keeps its settings in ``config.chump`` - the tag tree
:mod:`cdpexplorer.chump` reads - and the game can also read that tree as a text
file, ``config.txt``, which is what its own editor folder writes out.  The two
forms say the same thing in different shapes, and this is the step from one to
the other, laid out the way the game lays it out:

* one tag per line, indented two spaces for every container it sits inside;
* the value of a tag starting in column 40, whatever the name's length - short
  names get the padding, and a name that runs past column 38 gets two spaces;
* a container's name alone on its line with ``{`` under it and ``}`` after its
  tags, and an empty container with nothing between the two braces;
* a blank line over every container, carrying its own indent, so the eye can
  see where one settings block ends and the next begins;
* a file that opens with an empty line, and values written as the file stores
  them: numbers plain, a string in quotes with its line breaks left alone, a
  kuid in angle brackets, a float with a decimal point even when it is whole.

``config.txt`` is a text file somebody edits, so the bytes here are UTF-8 with
the byte-order mark and the ``\\r\\n`` line endings the game itself writes - the
mark is what tells Windows' Notepad that the accents in an author's name are
UTF-8 rather than its own older single-byte codepage.
"""

from __future__ import annotations

import struct

from .chump import CHUMP_MAGIC, ChumpError, HEADER_SIZE
from .kuid import KUID_BYTES, Kuid

__all__ = ["VALUE_COLUMN", "render_bytes", "render_text"]

#: the column a tag's value starts in, counted from the line's left edge
VALUE_COLUMN = 40

#: the indent one level of containers adds
INDENT = "  "

#: the value types, the same numbers the tags carry
CONTAINER = 0x00
INT32 = 0x01
FLOAT32 = 0x02
STRING = 0x03
BINARY = 0x04
NULL = 0x05
KUID = 0x0D

#: a text file on Windows, with the mark that says it is UTF-8
TEXT_BOM = b"\xef\xbb\xbf"


def render_text(document: bytes, *, eol: str = "\r\n") -> str:
    """The text form of a chump document: a pack's header, or a loose block.

    Everything the document holds is written - which for an asset's
    ``config.chump`` is the whole of the asset's settings - with the tags left
    in the order the file has them, because that order is how the game shows a
    config and how its own text files come out.

    :raises ChumpError: when the bytes are not a chump document, or its tags do
        not add up.
    """
    lines: list[str] = [""]
    begin, end = _span(document)
    _render_tags(document, begin, end, 0, lines, eol)
    return eol.join(lines) + eol


def render_bytes(document: bytes) -> bytes:
    """Those same lines as the bytes of a ``config.txt``: UTF-8, BOM, CRLF."""
    return TEXT_BOM + render_text(document).encode("utf-8", "surrogateescape")


def _span(document: bytes) -> tuple[int, int]:
    """Where a chump document's tags are: past its header, no further than it goes."""
    if len(document) < HEADER_SIZE:
        raise ChumpError(f"a chump block is at least {HEADER_SIZE} bytes, not {len(document)}")
    if document[:4] != CHUMP_MAGIC:
        raise ChumpError(f"not a chump block (it starts with {document[:4]!r})")
    length = struct.unpack_from("<I", document, 12)[0]
    return HEADER_SIZE, min(HEADER_SIZE + length, len(document))


def _render_tags(data: bytes, begin: int, end: int, level: int, lines: list[str], eol: str) -> None:
    """The tags of one container, written at this indent."""
    indent = INDENT * level
    tags = _read_tags(data, begin, end)
    for index, (name, value_type, value, tags_at, tags_end) in enumerate(tags):
        if value_type != CONTAINER:
            lines.append(_pad(name, indent) + _render_value(value_type, value, eol))
            continue
        # a blank line over a container, and only ever over a container: the tags
        # of a list sit level with each other with nothing between them.  The
        # blank carries this level's indent, which is how the game writes one.
        # The first container of a run needs none, because what is above it - the
        # brace it is inside, or the empty line that opens the file - already
        # sets it off, and none goes under a closing brace, because the gap over
        # the tag that follows is written by that tag when it needs one.
        if index:
            lines.append(indent)
        lines.append(indent + name)
        lines.append(indent + "{")
        _render_tags(data, tags_at, tags_end, level + 1, lines, eol)
        lines.append(indent + "}")


def _read_tags(data: bytes, begin: int, end: int) -> list[tuple[str, int, bytes, int, int]]:
    """Every tag of one container: name, value type, value, and for a container
    where its own tags are.

    A container's value is nothing but its sub-tags, so it runs to the end of the
    run this container belongs to; the check that the next tag starts where this
    one ended is what keeps a damaged document from being read as a plausible one.
    """
    tags: list[tuple[str, int, bytes, int, int]] = []
    position = begin
    while position < end:
        if position + 5 > end:
            raise ChumpError(f"the tags end in mid-tag at byte {position}")
        length = struct.unpack_from("<I", data, position)[0]
        name_size = data[position + 4]
        stop = position + 4 + length
        if length < 3 or name_size == 0 or name_size + 2 > length or stop > len(data):
            raise ChumpError(f"the tag at byte {position} says it is {length} bytes long")
        # length u32 | name length u8 (NUL counted) | name | NUL | type u8 | value
        name = data[position + 5:position + 4 + name_size].decode("utf-8", "surrogateescape")
        value_type = data[position + 5 + name_size]
        value_at = position + 6 + name_size
        tags.append((name, value_type, data[value_at:stop], value_at, stop))
        position = stop
    return tags


def _pad(name: str, indent: str) -> str:
    """The name, and the spaces that carry a value to :data:`VALUE_COLUMN`."""
    return indent + name + " " * max(VALUE_COLUMN - len(indent) - len(name), 2)


def _render_value(value_type: int, value: bytes, eol: str) -> str:
    """One tag's value, spelled the way the text file spells it."""
    if value_type == STRING:
        text = value.rstrip(b"\x00").decode("utf-8", "surrogateescape")
        # a string keeps its own line breaks; they come out as the line endings
        # the rest of the file uses, so the text does not mix the two
        return '"' + text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", eol) + '"'
    if value_type == NULL:
        return ""
    if value_type == KUID and len(value) % KUID_BYTES == 0:
        return ",".join(Kuid(chunk).as_string() for chunk in _chunks(value, KUID_BYTES))
    if value_type in (INT32, FLOAT32) and len(value) % 4 == 0:
        # a run of them is how a vector is stored - a centre, a colour, a
        # mesh-tree position - and it comes out comma separated, value by value
        numbers = struct.unpack(f"<{len(value) // 4}{'i' if value_type == INT32 else 'f'}", value)
        return ",".join(
            str(number) if value_type == INT32 else _render_float(number) for number in numbers
        )
    if value_type == BINARY:
        # nothing in an asset's settings holds raw bytes, and a file that does is
        # better seen than guessed at: b"..." says these are bytes, not text
        return f'b"{_as_bytes_text(value)}"'
    # a type this does not know, or a number whose bytes do not divide into the
    # numbers it claims: its number and its bytes, so nothing is lost
    return f'{value_type:02x}b"{_as_bytes_text(value)}"'


def _as_bytes_text(value: bytes) -> str:
    """Raw bytes with the ordinary characters kept and the rest spelled out."""
    out = []
    for byte in value:
        character = chr(byte)
        if character in '"\\':
            out.append("\\" + character)
        elif 0x20 <= byte < 0x7F:
            out.append(character)
        else:
            out.append(f"\\x{byte:02x}")
    return "".join(out)


def _render_float(value: float) -> str:
    """A float32 with the digits it really holds, and a decimal point either way."""
    if value != value:
        return "NaN"
    if value in (float("inf"), float("-inf")):
        return "Infinity" if value > 0 else "-Infinity"
    # seven digits is all a float32 keeps, and G style drops the zeros after:
    # the bytes of 3.7 are 3.700000047683716, and what a person wants to read -
    # and what reads back as the same float - is 3.7
    text = f"{value:.7g}" if abs(value) < 1e7 else f"{value:.15g}"
    if "e" in text:
        mantissa, _, exponent = text.partition("e")
        return f"{_with_a_point(mantissa)}e{int(exponent):+d}"
    return _with_a_point(text)


def _with_a_point(text: str) -> str:
    """A number with a decimal point: ``2.0`` rather than ``2``.

    The type is in the file rather than in the text, but a whole float written
    plain reads back as a whole number, and a list of them - a ``centre`` or a
    ``mesh-tree`` position - would come back as a list of integers.
    """
    return text if "." in text else f"{text}.0"


def _chunks(value: bytes, size: int) -> list[bytes]:
    """A value cut into the runs of ``size`` bytes it holds, if it holds any."""
    if len(value) % size:
        return [value]
    return [value[start:start + size] for start in range(0, len(value), size)]

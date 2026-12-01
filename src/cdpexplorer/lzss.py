"""The compressed files an asset carries: the decoder for the game's own LZSS.

Every file inside an asset's ``files`` container is a BINARY tag, and in a pack
that tag is not the file: it is the file run through ``Jet::LZSSCompress``, the
compressor in the game's kernel.  What one holds is a short header and a
payload::

    uncompressed size u32 | header u8 | payload

with the header split into ``(mode << 4) | method``.  The mode picks the window
- 256, 4096 or 16384 bytes back - and the method picks the algorithm:

    method 0            the file as it stands, nothing done to it
    mode 0, any method  byte-aligned LZSS with 3-bit lengths and an 8-bit distance
    mode 1 and 2, 1-6   byte-aligned LZSS with 16-bit tokens
    mode 1 and 2, 7-15  LZ77 with two adaptive Huffman trees

A CMPA archive may also carry its files with no compression at all, said so by
the asset's ``compression`` tag being empty; then the tag is the file and there
is no header to take off (:mod:`cdpexplorer.chump` answers that question, this
module only the header ones).

The two Huffman methods are Okumura's LZHUF with Trainz's own details, and the
rebuild at 0x8000 is not the textbook one: the tree is rebuilt in place, which
is why ties land where they do.  :class:`AdaptiveHuffman` below is an exact
emulation of the decompressor in ``Kernel_7c.dll`` (``0x10007860``), and what
it does is written up in ``lzss-format.md``.

:func:`decode_blob` takes a tag's value as it stands in the file, header
included, and gives the file back.  A blob that does not decode to the length
it declares is damaged - the format has no checksum, so a length that does not
add up is the only thing that says so - and raises :class:`LzssError`.
"""

from __future__ import annotations

import struct

__all__ = ["LzssError", "decode_blob"]

#: per-mode parameters, the table at ``0x1001914c``:
#: (window bits, distance-high symbols, distance-low bits)
MODE_TABLE = {0: (8, 16, 4), 1: (12, 64, 6), 2: (14, 64, 8)}

#: the length codes, the table at ``0x10019458``, as (base - 3, extra bits) for
#: the symbols from 0x100 up: a match is ``base + extra + 3`` bytes long
LEN_TABLE = [
    (0, 0), (1, 0), (2, 0), (3, 0), (4, 0), (5, 1), (7, 1), (9, 2),
    (13, 2), (17, 3), (25, 3), (33, 4), (49, 4), (65, 5), (97, 5), (129, 7),
]

#: the first of the sixteen length symbols, and the end-of-stream symbol after
#: the twelve the length codes do not use
FIRST_LENGTH_SYMBOL = 0x100
END_OF_STREAM = 0x110
#: symbols in the literal/length tree: 0..255 are the bytes, then the length
#: codes, then the end; the tree rounds that up to an even number of leaves
LITERAL_SYMBOLS = 0x111

#: what marks a ``son[]`` entry as a leaf rather than a pair of children
LEAF = 0x8000

#: a node that has been marked free, waiting for a parent, during a rebuild
UNPARENTED = -2


class LzssError(ValueError):
    """Raised for a blob that cannot be decoded, or decodes to the wrong length."""


class _Reader:
    """A position-tracked window over one payload, with an edge that complains.

    A damaged blob walks off the end of the payload more often than anything
    else goes wrong, and the caller wants to hear which file was damaged rather
    than to be handed an ``IndexError``.
    """

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.position = 0

    def byte(self) -> int:
        if self.position >= len(self.data):
            raise LzssError("the compressed data ended before the file it was holding")
        value = self.data[self.position]
        self.position += 1
        return value

    def u16(self) -> int:
        low, high = self.byte(), self.byte()
        return low | high << 8

    def u32(self) -> int:
        return (self.byte() | self.byte() << 8 | self.byte() << 16 | self.byte() << 24) & 0xFFFFFFFF

    def at_end(self) -> bool:
        return self.position >= len(self.data)


def _copy_match(out: bytearray, distance: int, length: int) -> None:
    """Copy ``length`` bytes from ``distance`` back, overlaps and all.

    A match may reach before the start of what has been written: the window
    starts zero-filled, so those bytes come out as zeros.  That is what fills
    the magic number of a TGA at the very start of a file.
    """
    for _ in range(length):
        out.append(out[-distance] if 0 < distance <= len(out) else 0)


def _decode_byte_lzss(payload: bytes, size: int) -> bytes:
    """Mode 0: byte-aligned LZSS, an 8-bit distance and 3-bit lengths.

    Control bits come from 32-bit flag words read LSB first, a new word taken
    as soon as the last one is used up.
    """
    reader = _Reader(payload)
    out = bytearray()
    flags = 0
    left = 0

    def bit() -> int:
        nonlocal flags, left
        if left == 0:
            flags = reader.u32()
            left = 32
        value = flags & 1
        flags >>= 1
        left -= 1
        return value

    while len(out) < size and not reader.at_end():
        if bit() == 0:
            out.append(reader.byte())
            continue
        code = bit() | bit() << 1 | bit() << 2
        if code == 7:
            code = reader.byte()
        _copy_match(out, reader.byte(), code + 3)
    return bytes(out[:size])


def _decode_token_lzss(payload: bytes, size: int, mode: int) -> bytes:
    """Modes 1 and 2 with a method below 7: LZSS with 16-bit tokens.

    Reconstructed from the decompressor's disassembly.  No file in the wild has
    been found written this way, so it is here because a pack could be.
    """
    window_bits = MODE_TABLE[mode][0]
    window_mask = (1 << window_bits) - 1
    length_mask = (1 << (16 - window_bits)) - 1

    reader = _Reader(payload)
    out = bytearray()
    flags = 0
    mask = 0

    def bit() -> int:
        nonlocal flags, mask
        mask = (mask << 1) & 0xFFFFFFFF
        if mask == 0:
            flags = reader.u32()
            mask = 1
        return 1 if flags & mask else 0

    while len(out) < size and not reader.at_end():
        if bit():
            token = reader.u16()
            code = (token >> window_bits) & length_mask
            if code == length_mask:
                code = reader.byte()
            _copy_match(out, token & window_mask, code + 3)
        elif bit():
            # a run of literals, three longer than the count that opens it
            count = reader.byte() + 3
            out += reader.data[reader.position:reader.position + count]
            reader.position += count
        else:
            out.append(reader.byte())
    return bytes(out[:size])


class _AdaptiveHuffman:
    """The game's own adaptive Huffman tree, node for node.

    ``freq[]`` is kept sorted ascending; ``son[]`` holds either ``LEAF | symbol``
    or the index of the first of two consecutive children; ``prnt[]`` is a node's
    parent and ``s2n[]`` maps a symbol to its leaf.  The root is the last node.
    """

    def __init__(self, symbols: int) -> None:
        leaves = (symbols + 1) & ~1  # the game rounds the leaf count up to even
        total = leaves * 2 - 1
        self.leaves = leaves
        self.root = total - 1
        self.freq = [0] * (total + 1)
        self.son = [0] * total
        self.prnt = [0] * total
        self.s2n = [0] * leaves

        for leaf in range(leaves):
            self.freq[leaf] = 1
            self.son[leaf] = LEAF | leaf
            self.s2n[leaf] = leaf
        first, node = 0, leaves
        while node < total:
            self.freq[node] = self.freq[first] + self.freq[first + 1]
            self.son[node] = first
            self.prnt[first] = self.prnt[first + 1] = node
            first += 2
            node += 1
        self.prnt[self.root] = -1
        self.freq[total] = 0xFFFFFFFF  # the sentinel the update loop stops on

    def decode(self, getbit) -> int:
        """One symbol, read bit by bit from ``getbit``, and the tree updated for it."""
        node = self.son[self.root]
        while not node & LEAF:
            node = self.son[node + getbit()]
        symbol = node & 0x7FFF
        self.update(symbol)
        return symbol

    def update(self, symbol: int) -> None:
        """Count ``symbol`` again and move its leaf up until the order holds."""
        if self.freq[self.root] >= 0x8000:
            self.rebuild()
        node = self.s2n[symbol]
        while True:
            self.freq[node] += 1
            weight = self.freq[node]
            if self.freq[node + 1] < weight:
                # swap with the last node whose weight is still below this one
                other = node + 2
                while self.freq[other] < weight:
                    other += 1
                other -= 1
                moved, mine = self.son[other], self.son[node]
                if moved & LEAF:
                    self.s2n[moved & 0x7FFF] = node
                else:
                    self.prnt[moved] = self.prnt[moved + 1] = node
                if mine & LEAF:
                    self.s2n[mine & 0x7FFF] = other
                else:
                    self.prnt[mine] = self.prnt[mine + 1] = other
                self.freq[node] = self.freq[other]
                self.freq[other] = weight
                self.son[node] = moved
                self.son[other] = mine
                node = other
            node = self.prnt[node]
            if node == self.root:
                break
        self.freq[self.root] += 1

    def _shift_up(self, slot: int) -> None:
        """Whatever stands in ``slot`` is about to move one place right."""
        child = self.son[slot]
        if child & LEAF:
            self.s2n[child & 0x7FFF] += 1
        else:
            self.prnt[child] += 1
            self.prnt[child + 1] += 1

    def rebuild(self) -> None:
        """Halve every weight and put the tree back together, in place.

        This is the game's own rebuild, not Okumura's ``reconst``: leaves stay in
        their slots, internal nodes are rebuilt from the pairs of unparented
        nodes, and a new node is moved *left* past everything heavier - which
        leaves it *after* the entries of the same weight - while a leaf pulled in
        from the right ends up *before* the leaves of the same weight.  Those two
        are what make the codes depend on this order exactly.
        """
        freq, son, prnt, s2n = self.freq, self.son, self.prnt, self.s2n
        root = self.root

        leaves_left = self.leaves
        for node in range(root + 1):
            if son[node] & LEAF:
                freq[node] = (freq[node] + 1) >> 1
            prnt[node] = UNPARENTED

        slot = 0  # the next free internal-node slot
        pair = 0  # the next unparented node to pair up
        while True:
            while pair < root and prnt[pair] != UNPARENTED:
                pair += 1
            if pair >= root:
                break
            first = pair
            pair += 2

            while slot <= root:
                if son[slot] & LEAF:
                    leaves_left -= 1
                elif prnt[slot] == UNPARENTED:
                    break
                slot += 1

            weight = freq[first] + freq[first + 1]
            position = slot
            freq[position] = weight
            following = slot + 1
            slot = following

            if freq[position - 1] > weight:
                # too far right: move it left, past everything heavier
                walk = position - 1
                while True:
                    self._shift_up(walk)
                    walk -= 1
                    if not freq[walk] > weight:
                        break
                walk += 1
                freq[walk + 1:position + 1] = freq[walk:position]
                son[walk + 1:position + 1] = son[walk:position]
                position = walk
            elif leaves_left > 0:
                # ... or pull the smaller leaves up into this slot, leaving free
                # internal-node slots behind them
                walker = following
                while True:
                    while not son[walker] & LEAF and walker < root:
                        walker += 1
                    if walker == root or freq[walker] >= weight:
                        break
                    freq[position] = freq[walker]
                    son[position] = son[walker]
                    prnt[position] = UNPARENTED
                    s2n[son[walker] & 0x7FFF] = position
                    leaves_left -= 1
                    son[walker] = 0
                    position = following
                    following = position + 1
                    slot = following
                    if leaves_left == 0:
                        break

            freq[position] = weight
            son[position] = first
            prnt[first] = prnt[first + 1] = position
        prnt[root] = -1


def _decode_huffman(payload: bytes, size: int, mode: int) -> bytes:
    """Modes 1 and 2 with a method of 7 or more: LZ77 with adaptive Huffman."""
    window_bits, high_symbols, low_bits = MODE_TABLE[mode]
    window_mask = (1 << window_bits) - 1
    position = 0

    def getbit() -> int:
        """One bit, LSB first within each byte; past the end, zeros."""
        nonlocal position
        byte = position >> 3
        value = payload[byte] if byte < len(payload) else 0
        bit = (value >> (position & 7)) & 1
        position += 1
        return bit

    def getbits(count: int) -> int:
        """``count`` raw bits, the first one read being bit 0 of the value."""
        return sum(getbit() << index for index in range(count))

    literals = _AdaptiveHuffman(LITERAL_SYMBOLS)
    highs = _AdaptiveHuffman(high_symbols)
    out = bytearray()

    while len(out) < size:
        symbol = literals.decode(getbit)
        if symbol == END_OF_STREAM:
            break
        if symbol < FIRST_LENGTH_SYMBOL:
            out.append(symbol)
            continue
        base, extra = LEN_TABLE[symbol - FIRST_LENGTH_SYMBOL]
        length = base + getbits(extra) + 3
        high = highs.decode(getbit)
        distance = ((high << low_bits) + getbits(low_bits)) & window_mask
        _copy_match(out, distance, length)
    return bytes(out[:size])


def decode_blob(blob: bytes) -> bytes:
    """The file a BINARY tag holds, header taken off.

    :raises LzssError: when the header is not one the game writes, the payload
        runs out, or the output is a different length from the one the header
        declares - which is how a single wrong byte in an archive shows up.
    """
    if len(blob) < 5:
        raise LzssError("the tag is too short to hold a compressed file")
    size = struct.unpack_from("<I", blob, 0)[0]
    header = blob[4]
    mode, method = (header >> 4) & 3, header & 0x0F
    payload = blob[5:]

    if method == 0:
        decoded = bytes(payload[:size])
    elif mode == 0:
        decoded = _decode_byte_lzss(payload, size)
    elif mode == 3:
        raise LzssError(f"header byte 0x{header:02x} names a mode the game never writes")
    elif method < 7:
        decoded = _decode_token_lzss(payload, size, mode)
    else:
        decoded = _decode_huffman(payload, size, mode)

    if len(decoded) != size:
        raise LzssError(
            f"the file says it is {size} bytes and came out {len(decoded)} bytes long"
        )
    return decoded

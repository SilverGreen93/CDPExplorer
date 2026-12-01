# CDP Compressed File Format Specification ("LZSS")

The files embedded in the **files** container of a CDP asset (see [CHUMP File Format Specification](chump-format.md)) are stored as BINARY (`04`) tags. The asset config says `compression "LZSS"`. In fact this is a family of methods implemented by the class `Jet::LZSSCompress`. The two methods used for most files combine LZ77 with adaptive Huffman coding, similar to Haruhiko Okumura's classic **LZHUF** but with Trainz-specific details.

The specification was determined by reverse-engineering and does not reflect any data provided by Auran/N3V:

* known-plaintext analysis of `MAV_BDt_interior.cdp` against the unpacked assets, then
* disassembly of `Jet::LZSSCompress` in `Kernel_7c.dll` (Trainz 2010 SP3). The decompressor is the second virtual method (`0x10007860`).

All multi-byte numbers are little-endian.

A reference decoder is available in [lzss/cdp_lzss.py](lzss/cdp_lzss.py). It decodes all 171 files of `MAV_BDt_interior.cdp` bit-exact, including 1.5 MB textures. An extraction/verification tool is in [lzss/cdp_extract.py](lzss/cdp_extract.py).

## Blob header

Every embedded file starts with a 5-byte header:

* 4 bytes: Uncompressed size (UInt32)
* 1 byte: Header byte => `(mode << 4) | method`
* n bytes: Payload (until the end of the tag)

The header byte is split into two fields (bits 6–7 are ignored):

* **mode** = `(header >> 4) & 3` - selects the window/distance parameters
* **method** = `header & 0x0F` - selects the algorithm

| mode | Window bits | Distance-high symbols | Distance-low bits | Max distance |
|------|-------------|-----------------------|-------------------|--------------|
| 0    | 8           | 16                    | 4                 | 256          |
| 1    | 12          | 64                    | 6                 | 4096         |
| 2    | 14          | 64                    | 8                 | 16384        |
| 3    | *invalid*   |                       |                   |              |

| method        | mode   | Algorithm                                              | Seen as  |
|---------------|--------|--------------------------------------------------------|----------|
| 0             | any    | [Stored](#stored)                                      | `00`     |
| 1–15          | 0      | [Byte LZSS, 3-bit lengths](#byte-lzss-mode-0)          | `06`     |
| 1–6           | 1, 2   | [Byte LZSS, 16-bit tokens](#byte-lzss-mode-1-2)        | *not seen* |
| 7–15          | 1, 2   | [LZ77 + adaptive Huffman](#lz77--adaptive-huffman)     | `19`, `29` |

What the encoder picks (observed): `00`/`06` for tiny files such as `*.texture.txt`, `19` (mode 1) for files smaller than 4096 bytes, and `29` (mode 2) for larger files.

Bytes that a match copies from before the start of the output are `00` (the window starts zero-filled). This happens for example in TGA headers.

## Stored

The payload is the original file, `size` bytes long.

* `24 00 00 00 | 00 | P r i m a r y = ...` => 36 bytes, stored

## Byte LZSS (mode 0)

A simple byte-aligned LZSS with an 8-bit distance.

* Control bits come from **32-bit flag words**, read **LSB first**. A new flag word is read from the stream (at the current position) whenever the previous 32 bits are used up. The first flag word directly follows the header byte.
* Per item:
  * flag bit `0` => **literal**: copy the next byte to the output
  * flag bit `1` => **match**:
    * 3 more flag bits (LSB first) => `n`
    * if `n == 7`: the next stream byte is `n`
    * length = `n + 3`
    * the next stream byte is the **distance** `d` (1..255)
    * copy `length` bytes from `output[-d]` (overlapping copies allowed)

### Example

`mutato1-mutato1.texture.txt` (49 bytes):

```
31 00 00 00                  size = 49
06                           header: mode 0, method 6
00 00 00 3C                  flag word 0x3C000000
"Primary=mutato1.tga\r\nAlpha"   26 literals (flag bits 0..25 = 0)
0B 13                        flag bits 26..29 = 1,1,1,1 -> n=7 -> length byte 0x0B -> 14, distance 0x13 = 19
"Ti"                         2 literals (flag bits 30,31 = 0)
00 00 00 00                  next flag word
"le=st\r\n"                  7 literals
```

The match copies `=mutato1.tga\r\n` from 19 bytes back.

## Byte LZSS (mode 1, 2)

> Reconstructed from the disassembly only. No file using it has been found yet.

With `W` = window bits of the mode (12 or 14):

* Control bits come from 32-bit flag words read LSB first, reloaded when exhausted, as in mode 0.
* Per item:
  * flag `1` => **match**: read a UInt16 token
    * distance = `token & ((1 << W) - 1)`
    * `n = (token >> W) & ((1 << (16 - W)) - 1)`; if `n` is the maximum value, the next stream byte is `n`
    * length = `n + 3`
  * flag `0`, then flag `1` => **literal run**: the next byte + 3 = count, followed by that many raw bytes
  * flag `0`, then flag `0` => **single literal** byte

## LZ77 + adaptive Huffman

### Bitstream

The payload is a single bitstream. Bits are read **LSB first within each byte** (bit 0 of byte 0 comes first). Multi-bit raw fields (extra length bits, low distance bits) are assembled **LSB first**: the first bit read is bit 0 of the value.

### Models

Two independent adaptive Huffman trees:

| Tree              | Symbols requested | Leaves (rounded to even) | Meaning                                                                    |
|-------------------|-------------------|--------------------------|----------------------------------------------------------------------------|
| Literal/length    | 273 (`0x111`)     | 274                      | `0..255` literal, `256..271` length code, `272` end of stream, `273` unused |
| Distance high     | from mode table   | 64 (16 for mode 0)       | upper bits of the distance                                                 |

### Decoding loop

```
while output size < size:
    c = decode(literal tree)
    if c == 272: stop                           // end-of-stream symbol
    if c < 256:
        output c
    else:
        (base, extra) = LENGTH_TABLE[c - 256]
        length   = base + read_bits(extra) + 3   // LSB first
        hi       = decode(distance tree)
        lo       = read_bits(LOW_BITS)           // LSB first; 6 for mode 1, 8 for mode 2
        distance = ((hi << LOW_BITS) + lo) & ((1 << WINDOW_BITS) - 1)
        copy length bytes from output[-distance] // overlap allowed
```

### Length table

The values below are stored in the DLL as `(base, extra)`. The match length is `base + extra_value + 3`.

| Symbol | Base | Extra bits | Lengths   |
|--------|------|------------|-----------|
| 256    | 0    | 0          | 3         |
| 257    | 1    | 0          | 4         |
| 258    | 2    | 0          | 5         |
| 259    | 3    | 0          | 6         |
| 260    | 4    | 0          | 7         |
| 261    | 5    | 1          | 8–9       |
| 262    | 7    | 1          | 10–11     |
| 263    | 9    | 2          | 12–15     |
| 264    | 13   | 2          | 16–19     |
| 265    | 17   | 3          | 20–27     |
| 266    | 25   | 3          | 28–35     |
| 267    | 33   | 4          | 36–51     |
| 268    | 49   | 4          | 52–67     |
| 269    | 65   | 5          | 68–99     |
| 270    | 97   | 5          | 100–131   |
| 271    | 129  | 7          | 132–259   |

The maximum match length is 259.

### Adaptive Huffman tree

Each tree has `N` leaves (an even number) and `T = 2N - 1` nodes stored in four arrays:

* `freq[T+1]` - node weights, always **sorted ascending**; `freq[T]` is a sentinel (`0xFFFFFFFF`)
* `son[T]` - `0x8000 | symbol` for a leaf, otherwise the index of the first of two **consecutive** children
* `prnt[T]` - parent node index
* `s2n[N]` - symbol → leaf node index

The root is node `R = T - 1`.

**Initialisation.** Leaf `i` (for `i < N`) holds symbol `i` with weight 1. Internal nodes `j = N .. T-1` take children `(2(j-N), 2(j-N)+1)`, so consecutive pairs are joined bottom-up. With 274 leaves, the first 36 symbols (`00`..`23`) start with 9-bit codes and the rest with 8-bit codes. For example, the first `'J'` (0x4A) is coded `00100110` = 0x4A − 0x24.

**Decoding a symbol.** `c = son[R]`; while `c` is not a leaf: `c = son[c + bit]`. The symbol is `c & 0x7FFF`. Then update the tree.

**Update** (symbol `s`):

```
if freq[R] >= 0x8000: rebuild()
c = s2n[s]
repeat:
    freq[c] += 1
    if freq[c+1] < freq[c]:
        l = last index with freq[l] < freq[c]       // l > c
        swap the contents of nodes c and l (freq, son; fix prnt / s2n of their children)
        c = l
    c = prnt[c]
until c == R
freq[R] += 1
```

**Rebuild** (when the root weight reaches `0x8000`). This is **not** Okumura's `reconst`. The tree is rebuilt *in place*:

1. For every node below the root: if it is a leaf, `freq = (freq + 1) >> 1` (the leaf stays in its slot). Mark every node, the root included, as unparented (`prnt = -2`).
2. Keep a cursor `slot` over the node array (starting at 0) and a counter of leaves not yet passed. Repeat until no unparented node is left below the root:
   1. Take the **first unparented node** `i` (scanning from just after the previous pair). Nodes `i` and `i+1` become siblings. Their weight is `f = freq[i] + freq[i+1]`.
   2. Advance `slot` to the next slot that holds an **unparented internal node**, counting the leaves passed. The new parent is written there: `freq[slot] = f`.
   3. If `freq[slot-1] > f`, the new node is out of order. Move it **left**, past every entry whose weight is greater than `f` (memmove `freq` and `son` one position to the right). Fix the parent links of moved internal nodes and the `s2n` of moved leaves.
   4. Otherwise, while leaves remain: find the next **leaf** to the right of the new node. If its weight is smaller than `f`, move that leaf into the new node's slot and turn the leaf's old slot into a free internal-node slot (`son = 0`). The new node then shifts one slot right. Repeat.
   5. Store the node: `son[pos] = i`, `prnt[i] = prnt[i+1] = pos`.
3. `prnt[R] = -1`.

The effect on ties is asymmetric. A new node moved left (step 3) ends up **after** existing entries of equal weight. A new node placed in step 4 ends up **before** leaves of equal weight. See `AdaptiveHuffman.reconst()` in the reference decoder for an exact implementation.

### Huffman example

`sound/cabin.txt` (header `19` = mode 1, method 9) starts with `\r\n\r\nsontkar switch_6.wav\r\n\r\n...`. The first 24 symbols are literals. The first match (`\r\n\r\n`, distance 24) is coded as:

```
literal/length symbol 257 (length 4, no extra bits)
distance tree code 000000        -> hi = 0
6 low bits         000110        -> LSB first = 24
```

The third match uses distance-tree code `11110` for the same `hi = 0`, because the tree has adapted by then. A length-8 match (symbol 261) carries one extra bit before the distance code.

## Implementation reference (Kernel_7c.dll, TS2010 SP3)

| Address      | Function                                                                 |
|--------------|--------------------------------------------------------------------------|
| `0x100118ac` | `Jet::LZSSCompress` vtable                                               |
| `0x100075d0` | compress (vtable[0])                                                     |
| `0x10007860` | decompress (vtable[1]): header parsing, both byte LZSS variants, Huffman loop |
| `0x10006510` | Huffman setup: literal tree `0x111` symbols, length base `0x100`, EOF `0x110`, distance tree from mode table |
| `0x10006400` | tree initialisation (rounds the leaf count up to even)                   |
| `0x10006940` | decode one symbol                                                        |
| `0x100067c0` | tree update                                                              |
| `0x10006570` | tree rebuild                                                             |
| `0x10006070` | read n raw bits (LSB first)                                              |
| `0x1001914c` | mode table: `{window bits, distance-high symbols, distance-low bits}` × 4 |
| `0x10019458` | length table: `{base, extra bits}` × 16                                  |

## Tools

* [lzss/cdp_lzss.py](lzss/cdp_lzss.py) - reference decoder: `decode_blob(blob)` takes the raw BINARY tag value (header included) and returns the decompressed bytes.
* [lzss/cdp_extract.py](lzss/cdp_extract.py) - walks a CDP and lists, extracts or verifies the embedded files:

```
python cdp_extract.py MAV_BDt_interior.cdp --list
python cdp_extract.py MAV_BDt_interior.cdp --out extracted
python cdp_extract.py MAV_BDt_interior.cdp --verify "<kuid:9999:61500>=D:\path\to\unpacked\asset"
```

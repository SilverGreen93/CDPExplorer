# CMPA File Format Specification (\*.cmpa)

A CMPA file ("CMP Archive", as Content Manager Plus calls it) is a container for many Trainz assets. It holds the same per-asset data as a CDP file (see [CHUMP File Format Specification](chump-format.md)): the asset's config plus its files. The difference is the packaging. A CDP is **one** big CHUMP document containing all assets. A CMPA is a small binary header followed by a **sequence of independent CHUMP documents, one per asset**, each with a record header that gives the asset's KUID and the offset of the next record. An application can therefore list, skip or extract assets without parsing the whole archive.

The specification was determined by reverse-engineering and does not reflect any data provided by Auran/N3V:

* structure analysis of 219 `.cmpa` files (195 parse cleanly end-to-end), and
* disassembly of the CMPA writer (function at `0x459020`) and reader (header and record loop around `0x4f3939`) in `TrainzUtil.exe` (Trainz 2010 SP3).

All numbers are little-endian.

## Overview

```text
+--------------------+
| File header        |  16 bytes (version 0) or 20 bytes (version 1)
+--------------------+
| Asset record 1     |  12-byte record header + CHUMP document (ACS$...)
+--------------------+
| Asset record 2     |
+--------------------+
| ...                |
+--------------------+
| End marker         |  8 bytes: FF FF FF FF FF FF FF FF
+--------------------+
```

## File header

Two header versions exist. They differ only in the build field.

### Version 0 (16 bytes)

* 4 bytes: File ID: Always `crak` (63 72 61 6B)
* 4 bytes: Version: `00 00 00 00`
* 4 bytes: Archive size (UInt32) - total file length in bytes, header included
* 4 bytes: Archive ID (UInt32) - see [Archive ID](#archive-id)

### Version 1 (20 bytes)

* 4 bytes: File ID: Always `crak` (63 72 61 6B)
* 4 bytes: Version: `01 00 00 00`
* 4 bytes: Trainz build (Float32) - the `trainz-build` of the program that created the archive, e.g. `66 66 46 40` = 3.1
* 4 bytes: Archive size (UInt32) - total file length in bytes, header included
* 4 bytes: Archive ID (UInt32) - see [Archive ID](#archive-id)

Observed build values: 2.9 (TS2009), 3.1 (TS2010), 3.5 (TS12). TS2010 SP3 itself writes 3.3. When reading, it computes `round(build × 100)`. If the result is 330, it uses a different install mode for the assets (mode 10 instead of 2).

### Archive size

The writer first stores the placeholder `0xFEEDCEEB`, writes all records, then seeks back and patches in the final file length. The reader compares this field with the real file length (it seeks to the end of the stream) and rejects the archive on a mismatch. This makes truncated downloads easy to detect.

### Archive ID

A 32-bit value written from a parameter of the export request. On import the reader compares it with a value supplied by its caller. What the value means is not known. Observed values range from small integers (often similar to KUID content numbers, e.g. `0x000186A2` = 100002) to apparently random 32-bit numbers. When writing a new archive, any value should do. When reading, it can be ignored.

## Asset record

Each record starts with a 12-byte header:

* 8 bytes: KUID of the asset, in **NNNNUUUV** order (ContentID first, then UserID+Version; see [KUID Format Specification](kuid-format.md))
* 4 bytes: End offset (UInt32) - **absolute** file offset of the first byte after this record, i.e. the start of the next record
* n bytes: CHUMP document of the asset, a complete `ACS$` file: 16-byte header + tags

The end offset always equals `record start + 12 + 16 + CHUMP content length`.

### End marker

The list of records ends with a KUID of `FF FF FF FF FF FF FF FF` (`<kuid:-1:-1>`). There is no end offset and no data after it: the end marker is the last 8 bytes of the file. The reader compares against the internal "null KUID" (UserID −1, ContentID −1).

### Record CHUMP

The CHUMP document in a record has the same content as one asset sub-container (`assets` → `<kuid:...>`) of a CDP file. Its top-level tags are the asset's config.txt, followed by:

* **compression** - string, either `"LZSS"` or **empty** (a string tag with zero value bytes, not even a null terminator)
* **files** - container with one BINARY (`04`) tag per file. Sub-folders appear as nested containers, exactly as in a CDP.

These two tags are always the last two tags of the record. Unlike a CDP, records do **not** carry a `dsid` tag.

If `compression` is `"LZSS"`, every file blob has the compressed format described in the [CDP Compressed File Format Specification](lzss-format.md): 4-byte size + header byte + payload. If `compression` is empty, the BINARY value is the raw file content with no header. The choice is made per asset and both kinds can appear in the same archive. Of 1,871 assets checked, 1,723 were LZSS-compressed and 148 were stored raw.

The record header KUID is the authoritative identifier of the asset. The `kuid` tag inside the CHUMP usually has the same value. However, some legacy built-in assets store `kuid` as a plain integer (type `01`), meaning `<kuid:-1:N>`, or as a string. When importing, the reader extracts the KUID from the CHUMP and skips the record if it does not match the header.

## Differences between CDP and CMPA

| Aspect                  | CDP (`*.cdp`)                                              | CMPA (`*.cmpa`)                                              |
|-------------------------|------------------------------------------------------------|--------------------------------------------------------------|
| Magic                   | `ACS$`                                                     | `crak`                                                       |
| Structure               | One CHUMP document                                         | Header + one CHUMP document per asset + end marker           |
| Asset index             | `contents-table` container                                 | Record headers (KUID + end offset), walkable without parsing |
| Per-asset container     | `assets` → `<kuid:…>` sub-container                        | Top level of the record's CHUMP                              |
| Archive-level tags      | `contents-table`, `kuid-table`, `obsolete-table`, `kind "archive"`, `package-version`, `username` | none                                     |
| File compression        | `compression "LZSS"`                                       | `compression "LZSS"` or empty (raw files)                    |
| `dsid` (download ID)    | Present for DLS-original assets                            | Not present                                                  |
| Integrity check         | none                                                       | Total file size in the header                                |
| Thumbnail               | Optional `thumbnail` BINARY tag at top level               | none                                                         |
| Typical size            | small, a few assets                                        | Up to several GB (e.g. 1,690 assets / 1.6 GB observed)       |

## Example

`SYM_panto.cmpa` (version 0, 164,515 bytes):

```text
00000000: 63 72 61 6B                    "crak"
00000004: 00 00 00 00                    version 0
00000008: A3 82 02 00                    archive size = 0x000282A3 = 164515 (= file length)
0000000C: 27 06 EF 73                    archive ID
00000010: 0E DF 00 00 3F 42 0F 00        record KUID (NNNNUUUV) = <kuid:999999:57102>
00000018: D9 D4 00 00                    end offset = 0xD4D9
0000001C: 41 43 53 24 01 00 00 00 ...    CHUMP of the asset ("ACS$", version 1, ..., length 0xD4AD)
          ...                            kuid <kuid:999999:57102>, region "Romania", ...
          ...                            compression "LZSS", files { ... }
0000D4D9: ...                            next record
...
0002829B: FF FF FF FF FF FF FF FF        end marker (last 8 bytes of the file)
```

`BIMS.V5.Final.cmpa` (version 1) starts like this:

```text
00000000: 63 72 61 6B                    "crak"
00000004: 01 00 00 00                    version 1
00000008: 66 66 46 40                    trainz-build 3.1
0000000C: 6C 23 D9 13                    archive size = 332,997,484
00000010: 53 E1 6A 6E                    archive ID
00000014: E5 03 00 00 37 75 07 00        record KUID = <kuid:488759:997>
0000001C: 60 CF 28 00                    end offset = 0x28CF60
00000020: 41 43 53 24 ...                CHUMP (compression "", raw files)
```

This copy of `BIMS.V5.Final.cmpa` is **incomplete**: it is 192,753,664 bytes long, but the header declares 332,997,484. Record 227 is cut off and the end marker is missing. The first 226 assets are intact and can be extracted.

## Reading algorithm

```text
read magic, version
if version == 0: read size, id                 ; records start at 0x10
else:            read build (float), size, id  ; records start at 0x14
if size != file length: archive is truncated or damaged
pos = start of records
loop:
    kuid = read 8 bytes at pos (NNNNUUUV)
    if kuid == FF FF FF FF FF FF FF FF: break
    end  = read UInt32
    parse CHUMP at pos + 12 (ACS$ header, length at +12)
    files: if compression == "LZSS" decode each blob, else use it as is
    pos = end
```

## Damaged files seen in the wild

* **Truncated** (`BIMS.V5.Final.cmpa`): file shorter than the header size. Records can be read up to the cut, and a record whose end offset lies beyond the end of the file is incomplete.
* **Zero-filled** (`bmee20-55.cmpa`, `le3400.cmpa`): header size matches, but from some record onward the data is all zeros (the file was preallocated and never fully written). The record header then reads as KUID `0:0` with end offset 0.
* **Not an archive** (`lde_gm.cmpa`, `metrou_v1_beta_galben.cmpa`): no `crak` signature (the file starts with zeros).
* **Corrupted payload** (`M_Udar.cmpa`, file `em 212 v (1).tga`): the archive structure is fine, but one byte inside an LZSS-compressed blob is wrong (verified against an intact copy of the same asset in a CDP). The adaptive Huffman stream gets out of sync after the bad byte. It produces garbage, a distance of 0 and an early end-of-stream symbol, so the output is shorter than the declared size. The format has no checksum, so this is detectable only by the length mismatch.

Validation on the archives found on disk (files under 150 MB): 195 archives (184 version 0, 11 version 1) parse completely with a matching size and end marker. In them, 48,138 LZSS-compressed files decode to their declared size. The only exceptions are the two damaged cases above.

# Trainz User Name Table (`assets.tdx` records, `local_assets.tdx`)

A kuid says which account made an asset - its user id half is that account's number - but it says it as a number. Trainz keeps the names those numbers belong to in a table inside its own `UserData/assets.tdx`, so the same account is never asked about twice. **CDP Explorer keeps the same records in a file of its own**, `%APPDATA%\CDPExplorer\local_assets.tdx`, and never writes to the game's file.

The record encoding is the game's, so a person's own tools read both files. What is *not* the game's is the container: this program's file is a plain stream of records, nothing else.

Determined by reverse engineering, and not from anything Auran/N3V published:

* a record chain walked inside a real `D:\Games\TANE\UserData\assets.tdx` (165,503,307 bytes), from a known account outward: 2,020 records, 43,304 bytes, at offsets `0x09D56E9A` to `0x09D617C2`; and
* the answers of the profile page the game queries (see [Where the names come from](#where-the-names-come-from)).

All numbers are little-endian unsigned 32-bit.

## Overview

```text
+--------------------+
| Record 1           |  4 + name length + 8 bytes
+--------------------+
| Record 2           |
+--------------------+
| ...                |
+--------------------+
| (end of file)      |  no count, no marker, no padding
+--------------------+
```

The game's own copy wraps the same records in a container with a count in front of them; this program's file has no count and no header at all. The only thing that tells the two files apart is the first four bytes: the game's container starts `DB A2 EB CE`, and a record stream cannot, because its first four bytes are a name length and a name of zero length is not a record.

## Record

* 4 bytes: Name length (UInt32) - the name **including** its NUL terminator
* n bytes: Name - the account name, NUL-terminated
* 4 bytes: Profile id (UInt32)
* 4 bytes: User id (UInt32)

Total `12 + name length`. The three fields after the length are read straight off the end of the name, so a record is only as long as its own length field says, and the next record starts immediately after it.

The two ids are the same numbers the game uses elsewhere. A kuid's user id half is 21 bits and signed, so `#-1`, the maker of every built-in asset, is a user id a person actually sees in an old pack; it is stored as `FF FF FF FF` and read back as `-1`. CDP Explorer writes and reads both ids that way, as 32-bit two's complement.

## The names the game stores

Walking the chain in the copy examined:

The chain walks end to end; the figures behind the word "checked" are for the 1,968 records from `vvmm` to the end of the chain, the ones read forward.

| Observed                                     | Value                                                            |
|----------------------------------------------|------------------------------------------------------------------|
| Records in the chain                         | 2,020, in 43,304 bytes (21.4 bytes per record)                   |
| Count field in front of the chain            | `E3 07 00 00` = 2,019, one short of the records that walk        |
| Name lengths (1,968 checked)                 | 3 to 21 characters; longest seen `isambardkingdombrunel`         |
| Case (1,968 checked)                         | every one lowercase (`vvmm`, not `VVMM`)                         |
| Encoding (checked)                           | one byte per character, a Windows codepage: `mümmel` is `6D FC 6D 6D 65 6C`, `cozmo®` carries `AE` - not UTF-8; 3 names of 1,968 needed it |
| `profileid == userid - 30000`                | 1,433 of 1,968; the rest differ, so it is a habit, not a rule    |
| Records with `profileid` of 0                | 6 (e.g. `trainz4you.dk`, `rbr`)                                  |
| Records with a user id of 0                  | 1: `auran`, profile id 6,869                                     |
| User ids above `0x7FFFFFFF`                  | none in this copy                                                |
| Order                                        | not sorted by either id; `vvmm` sits among ids near 40,000        |

A user id of 0 is a real account, not an empty slot: the profile page answers `userid 0, profileid 6869, username Auran`, which is exactly the record the game keeps. A reader that skips records with a zero id - the obvious thing to do - loses it.

## Example: this program's file

`local_assets.tdx` after three lookups:

```text
00000000: 05 00 00 00 56 56 4D 4D 00 23 C7 06 00 53 3C 07  ....VVMM.#...S<.
00000010: 00 09 00 00 00 48 65 6C 70 64 65 73 6B 00 01 00  .....Helpdesk...
00000020: 00 00 FF FF FF FF 0A 00 00 00 73 68 61 67 67 79  ..........shaggy
00000030: 5F 50 4C 00 C1 8B 05 00 F1 00 06 00              _PL.........
```

* `05 00 00 00` `VVMM\0` `444195` `474195`
* `09 00 00 00` `Helpdesk\0` `1` `-1` (`FF FF FF FF`)
* `0A 00 00 00` `shaggy_PL\0` `363457` `393457`

## Example: the same record inside the game's file

`vvmm` at `0x09D572D1` of `D:\Games\TANE\UserData\assets.tdx`, and the record after it:

```text
09D572D1: 05 00 00 00 76 76 6D 6D 00 23 C7 06 00 53 3C 07  .....vvmm.#...S<.
09D572E1: 00 08 00 00 00 61 72 61 64 6C 61 77 00 46 2B 00  .....aradlaw.F+.
09D572F1: 00 76 A0 00 00 ...                              .v...
```

* `vvmm` - profile id `0x06C723` = 444195, user id `0x073C53` = 474195
* `aradlaw` - profile id `0x00002B46` = 11078, user id `0x0000A076` = 41078

The chain ends at `0x09D617C2`, where an `ACS$` CHUMP document - one of the game's assets - begins. The names are not in a file of their own: they sit in the middle of the game's asset database, which is why a table of names written next to this program has to be a separate file.

## Reading algorithm

```text
if file starts with DB A2 EB CE: it is the game's container, not a name table
pos = 0
while pos + 12 <= end of file:
    length = read UInt32 at pos
    if length < 1 or pos + 12 + length > end of file: stop, the rest is untrustworthy
    raw = bytes at pos + 4, length bytes
    if raw does not end in NUL: stop
    name = raw without its NUL
    profileid, userid = two UInt32 at pos + 4 + length
    if name is not empty: report userid, profileid, name
    pos = pos + 12 + length
```

The walk stops rather than resynchronising. A name table is small and cheap to redo, so half a file is worth reading for the records in front of the damage and not worth guessing at after it.

## Damaged and unexpected files

* **Cut short** - a program stopped halfway leaves a final record whose length runs past the end of the file. Everything before it is intact and is kept.
* **A folder instead of a file** - read as no names at all, with no complaint.
* **The game's `assets.tdx` copied over this program's file** - the signature at byte 0 says what it is, and the program says so in the status line instead of reading 165 MB of assets as a name table.
* **A name that is empty** (`length` of 1, just the NUL) - no name to show, so the record is passed over; `pack_record` refuses to write one.
* **Bytes that are not a name this program can show** - the bytes are decoded leniently and kept; a name that came out of another program's codepage may carry a replacement character rather than the accented letter it was.

## CDP Explorer's differences from the game's table

| Aspect              | The game's `assets.tdx` chain                       | `local_assets.tdx`                                        |
|---------------------|-----------------------------------------------------|-----------------------------------------------------------|
| Container           | inside the signed database, with a count in front   | bare records, from byte 0                                 |
| Case of the name    | lowercased                                          | spelled the way the server spells it (`VVMM`)             |
| Encoding of the name| one byte per character, Windows codepage            | UTF-8                                                     |
| Who is in it        | every account the game was told about               | only accounts this program looked up, on this computer    |
| Not-found answers   | kept in `UserData/cache/internet/*.php` for the run | not written down at all, so they are asked again          |

Case and encoding are the two to know before pointing another program at this file: the bytes of a `vvmm` record here read `VVMM`, and a name with an accented letter here is two bytes rather than one.

## Where the names come from

```text
GET http://www.auran.com/games/gamefiles/trainz/scripts/profile_details.php
        ?SearchCriteria=<user id>&SearchType=1
```

The page the game's own executable asks, found in it as a format string. `SearchType=1` searches by user id; `SearchType=3` searches by name. The answer is text, not JSON:

```text
0                     0
{                     {
userid 474195         userid 4033655
profileid 444195      result "NOT FOUND"
username VVMM         }
}
```

A leading status line, then one block of braces per record, each line a word and a value, the value quoted when it holds a space (`result "NOT FOUND"`, and a `username` quoted the same way when an account name contains one). A block without a `username` is the account not being there; a block whose `userid` is not the one asked for is ignored. Negative ids are asked for as written: `SearchCriteria=-1` answers `Helpdesk`.

This program asks one id at a time with a pause between requests - the page answers in about a third of a second - and only for ids that are in an opened pack and not already in the table. A name is written as soon as it arrives, so a program closed halfway through a run of lookups keeps what it already paid for.

"""A Trainz KUID: the 8-byte identity of an asset.

A kuid is two numbers - a user id and a content id - with a version number
tucked into the top of the user id, which is what tells a ``<kuid:...>``
apart from a ``<kuid2:...:...:...>``.  On disk it is eight little-endian
bytes, laid out as the format note calls it, ``UUUVNNNN``::

    bytes 0-3   user id, little-endian, of which:
                    bit 0 of byte 3      sign of the (25 bit) user id
                    bits 1-7 of byte 3   version, 0..127
    bytes 4-7   content id, little-endian signed int32

Keeping the bytes as the one true form is what makes the odd cases come out
right: a user id over 2^24 overflows into the version bits and reads back
negative, ``<kuid:16777400:123456>`` becoming ``<kuid2:-16777032:123456:0>``,
and a content id over 2^31 reads back as the negative number the game uses.
Two kinds that only differ in how the same bytes are written are the same
kuid, so equality and hashing here compare the bytes: ``<kuid:224567:2943774475>``
and ``<kuid:224567:-1351192821>`` are one and the same asset.

The text forms the game writes are read as-is:

    ``<kuid:474195:10010>``            a plain kuid
    ``<kuid2:474195:10010:1>``         a kuid2, with its version
    ``474195:10010``                   a kuid without the keyword
    ``<kuid2:146087:27023>``           a kuid2 missing its version, which is 127

and :meth:`Kuid.as_string` writes whichever of the first two the bytes call
for, matching what the game itself prints.  :meth:`Kuid.as_kuid2_string`
writes the long one whenever it is asked for - except over a negative user
id, where those version bits are only the sign and so name the asset wrongly.
"""

from __future__ import annotations

import re
import struct

__all__ = ["Kuid", "KUID_BYTES"]

#: how many bytes a kuid is on disk
KUID_BYTES = 8

_INT32_MIN = -(2**31)
_INT32_MAX = 2**31 - 1
_UINT32_MAX = 2**32 - 1

#: a leading number, the way the old tool's ``Val()`` read one: a sign and
#: digits, stopping at the first character that is not part of the number
_LEADING_NUMBER = re.compile(r"[+-]?\d+")


def _as_int32(number: int) -> int:
    """Fold ``number`` into a signed 32-bit int, the way the file stores it.

    A number over 2^31 is the game's own way of writing a negative content id,
    so it wraps; anything outside the unsigned 32-bit range is a mistake and
    counts as 0.
    """
    if number > _UINT32_MAX or number < _INT32_MIN:
        return 0
    if number > _INT32_MAX:
        return struct.unpack("<i", struct.pack("<I", number))[0]
    return number


def _number_in(text: str) -> int:
    """The first number in ``text``, or 0 when there is none."""
    match = _LEADING_NUMBER.search(text.strip())
    return int(match.group()) if match else 0


class Kuid:
    """One kuid, held as the eight bytes a CDP file stores.

    Make one from the bytes in a file, from the text in a config file, or
    from the parts::

        Kuid(b"\\x53\\x3c\\x07\\x00\\xe9\\x86\\x01\\x00")
        Kuid("<kuid:474195:10010>")
        Kuid(user_id=474195, content_id=10010)

    An empty ``Kuid()`` is the null kuid ``<kuid:0:0>``, which is what an
    asset's identity looks like before its tags have been read.
    """

    __slots__ = ("_value",)

    def __init__(
        self,
        value: bytes | bytearray | str | None = None,
        user_id: int | None = None,
        content_id: int | None = None,
        version: int | None = None,
    ) -> None:
        self._value = bytearray(KUID_BYTES)
        if isinstance(value, (bytes, bytearray)):
            self.set_kuid(value)
        elif isinstance(value, str):
            self.set_kuid(value)
        elif value is not None:
            raise TypeError(f"a kuid comes from bytes or text, not {type(value).__name__}")

        if user_id is not None:
            self.set_user_id(user_id)
        if content_id is not None:
            self.set_content_id(content_id)
        if version is not None:
            self.set_version(version)

    # ------------------------------------------------------------------
    # setting
    # ------------------------------------------------------------------
    def set_kuid(self, kuid: bytes | bytearray | str) -> bool:
        """Take the kuid from a CDP file's bytes or from its text form.

        Text is read as leniently as the game reads it, so a name in a CDP's
        ``assets`` container and a line in a config file both land on the same
        bytes.  Returns False when the text holds nothing that could be a
        kuid; the bytes are then left as they were.
        """
        if isinstance(kuid, (bytes, bytearray)):
            if len(kuid) < KUID_BYTES:
                return False
            self._value = bytearray(kuid[:KUID_BYTES])
            return True

        return self._set_from_text(str(kuid))

    def set_kuid_from_hex(self, hex_kuid: str) -> bool:
        """Take the kuid from its hex form, ``"53 3C 07 00 E9 86 01 00"``.

        Spaces, dashes, colons and commas all separate the eight bytes, since
        the old tool accepted all of them.  Returns False when there are not
        eight whole bytes of hex in the text.
        """
        parts = re.split(r"[ \-:,]", hex_kuid)
        if len(parts) < KUID_BYTES:
            return False
        try:
            self._value = bytearray(int(part, 16) & 0xFF for part in parts[:KUID_BYTES])
        except ValueError:
            return False
        return True

    def set_user_id(self, user_id: int) -> None:
        """Store the user id, whose top bits are also the version bits.

        A user id needs 25 bits - 24 of number and the sign in the 25th - so
        one past that spills into the version, exactly as it does in the game.
        """
        self._value[0:4] = struct.pack("<i", _as_int32(user_id))

    def set_content_id(self, content_id: int) -> None:
        """Store the content id as a signed 32-bit int."""
        self._value[4:8] = struct.pack("<i", _as_int32(content_id))

    def set_version(self, version: int) -> bool:
        """Store the version in the seven bits above the user id's sign bit.

        Returns False for a version that cannot be stored, which is anything
        outside 0..127.
        """
        if not 0 <= version < 128:
            return False
        self._value[3] = (self._value[3] & 0x01) | (version << 1)
        return True

    def _set_from_text(self, kuid: str) -> bool:
        """Read a kuid written out in text, with or without its keyword."""
        if not kuid:
            return False

        parts = kuid.split(":")
        named = "kuid" in parts[0].lower()

        if named:
            if len(parts) < 3:
                return False  # "kuid" with no user and content to go with it
            self.set_user_id(_number_in(parts[1]))
            self.set_content_id(_number_in(parts[2]))
            if len(parts) == 3 and "kuid2" in parts[0].lower():
                # <kuid2:146087:27023> - a kuid2 written without a version is
                # always version 127
                self.set_version(127)
            elif len(parts) > 3:
                self.set_version(_number_in(parts[3]))
        else:
            if len(parts) < 2:
                return False  # 12345 alone is not a kuid
            self.set_user_id(_number_in(parts[0]))
            self.set_content_id(_number_in(parts[1]))
            if len(parts) > 2:
                self.set_version(_number_in(parts[2]))
        return True

    # ------------------------------------------------------------------
    # reading back
    # ------------------------------------------------------------------
    @property
    def user_id(self) -> int:
        """The user id, with only its sign bit kept from the version bits."""
        sign = self._value[3] & 0x01
        if sign:
            # sign-extend the 25-bit value so a negative user id reads negative
            return struct.unpack("<i", bytes(self._value[0:3]) + b"\xff")[0]
        return struct.unpack("<I", bytes(self._value[0:3]) + b"\x00")[0]

    @property
    def content_id(self) -> int:
        """The content id as a signed 32-bit int."""
        return struct.unpack("<i", bytes(self._value[4:8]))[0]

    @property
    def version(self) -> int:
        """The version, 0..127: the seven bits above the user id's sign bit."""
        return self._value[3] >> 1

    @property
    def kuid_bytes(self) -> bytes:
        """The eight bytes a CDP file stores for this kuid."""
        return bytes(self._value)

    @property
    def reversed_bytes(self) -> bytes:
        """The bytes with user and content swapped, ``NNNNUUUV``.

        Map and session files write a kuid the other way round, so this is
        what to search for in those.
        """
        return bytes(self._value[4:8]) + bytes(self._value[0:4])

    @property
    def hex_string(self) -> str:
        """The kuid as eight hex byte pairs: ``"53 3C 07 00 E9 86 01 00"``."""
        return " ".join(f"{byte:02X}" for byte in self._value)

    @property
    def reversed_hex_string(self) -> str:
        """The reversed bytes as hex: ``"E9 86 01 00 53 3C 07 00"``."""
        return " ".join(f"{byte:02X}" for byte in self.reversed_bytes)

    @property
    def kuid_hash(self) -> int:
        """The one-byte hash the game uses to sort assets into folders.

        Every byte xored together, minus the version: two kinds that differ
        only in version hash the same, which is how an updated asset stays in
        the same place.
        """
        hash_value = 0
        for byte in self._value:
            hash_value ^= byte
        if not self._value[3] & 0x01:
            # a positive user id keeps its version in these bytes, so xor the
            # whole byte back out; a negative one reads as 127 anyway
            hash_value ^= self._value[3]
        return hash_value

    def as_string(self) -> str:
        """Write the kuid the way the game would: ``<kuid:...>`` or ``<kuid2:...>``.

        The version only earns its place when it says something the user id
        cannot on its own: a positive user id with a version, or a negative
        one with no version at all (which is the overflow case, not 127).
        """
        version = self.version
        user_id = self.user_id
        wants_kuid2 = (version > 0 and user_id > 0) or (version == 0 and user_id < 0)

        if wants_kuid2:
            return f"<kuid2:{user_id}:{self.content_id}:{version}>"
        return self.as_kuid_string()

    def as_kuid_string(self) -> str:
        """Always the short form, ``<kuid:474195:10010>``, whatever the version says."""
        return f"<kuid:{self.user_id}:{self.content_id}>"

    def as_kuid2_string(self) -> str:
        """The long form, ``<kuid2:474195:10010:0>``, version and all.

        A negative user id is written short after all, and that is not an
        oversight: the seven version bits above it are the sign extension of a
        user id that ran over out of its 24 bits, so they read as 127 - a
        version nobody ever gave the asset, and one that would spell a kuid
        differently from the way the game and the old tool spell it.
        """
        if self.user_id < 0:
            return self.as_kuid_string()
        return f"<kuid2:{self.user_id}:{self.content_id}:{self.version}>"

    def as_class_string(self) -> str:
        """The kuid with its version taken off: ``<kuid:474195:10010>``.

        The game calls the user id and content id together an asset's class:
        `<kuid:123:1234>` and `<kuid2:123:1234:2>` are one asset in two
        versions, and both say `<kuid:123:1234>` here, which is how several
        versions of one asset are recognised as such.  Written in the short
        form because there is no version left to write.
        """
        return self.as_kuid_string()

    # ------------------------------------------------------------------
    # comparing
    # ------------------------------------------------------------------
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Kuid):
            return NotImplemented
        return self._value == other._value

    def __hash__(self) -> int:
        return hash(bytes(self._value))

    def __str__(self) -> str:
        return self.as_string()

    def __repr__(self) -> str:
        return f"Kuid({self.as_string()!r})"

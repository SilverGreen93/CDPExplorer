"""Who made an asset: the account name behind the user id half of a kuid.

A kuid already says which account made an asset - its user id half is exactly
that - but it says it as a number.  Trainz itself asks Auran for the name behind
the number and keeps the answers in a small table in its own UserData folder, so
the same account is never asked about twice; this does the same thing in a file of
its own, beside the settings, and never touches the game's::

    ask     GET .../trainz/scripts/profile_details.php?SearchCriteria=474195&SearchType=1

    answer  0                 unknown   0
            {                           {
            userid 474195               userid 4033655
            profileid 444195            result "NOT FOUND"
            username VVMM               }
            }

Nothing here opens a window and nothing here is asked twice in one run: the
window hands over the ids it does not have a name for, one HTTP request per id,
and the answers land back as signals.  An id the server does not know is left
without a name - the listing keeps showing ``#4033655`` - and it is deliberately
not written to the file, because the answer belongs to the server and an account
can appear later; the game re-asks those too.  The ids that were never accounts -
``#0``, ``#-2``, and every other negative one - are named by :func:`reserved_name`
instead of asked for, and are kept out of the file in both directions.

The file itself is the record stream Trainz writes into ``assets.tdx``, described
in ``tdx-format.md``: a length, the name, two numbers, over and over.  Same bytes,
so a person's own tools read both.
"""

from __future__ import annotations

import struct
import urllib.parse
import urllib.request
from pathlib import Path

from .settings import settings_file

__all__ = [
    "AUTHORS_NAME",
    "RESERVED_NAMES",
    "AuthorCache",
    "authors_file",
    "lookup",
    "parse_reply",
    "read_records",
    "pack_record",
    "reserved_name",
]

#: the cache's own file, named as Trainz names its user table
AUTHORS_NAME = "local_assets.tdx"

#: what the game's own ``assets.tdx`` starts with: a file that starts this way is
#: the game's whole database, not this program's plain table of names
GAME_TDX_MAGIC = b"\xdb\xa2\xeb\xce"

#: the page Auran's game scripts use for a profile lookup, and the kind of
#: search that asks by numeric user id
PROFILE_URL = "http://www.auran.com/games/gamefiles/trainz/scripts/profile_details.php"
SEARCH_BY_USER_ID = 1

#: what the game calls itself on this request, which is what the page expects
USER_AGENT = "TANE/5.0"

#: how long to wait for one answer before giving up on it
LOOKUP_TIMEOUT = 15.0

#: the author ids that are not accounts, settled here rather than asked for:
#: an asset with nobody written after it, and a maker Trainz does not know
RESERVED_NAMES = {0: "-", -2: "unknown"}

#: and every other negative id belongs to the game's own maker
BUILTIN_AUTHOR_NAME = "Auran"


def reserved_name(user_id: int) -> str:
    """What an author id always means, or nothing when it is a real account.

    The negative ids are the game's own.  ``#-2`` stands for a maker nobody
    knows, ``#0`` for nobody at all, and the rest of them - ``#-1`` above all,
    which every built-in asset carries, along with the overflowed ones a broken
    kuid produces - are Auran's own files.  The page gives those numbers other
    answers (``Auran`` for ``0``, ``Helpdesk`` for ``-1``), which is a story
    about old logins rather than about the assets, so the names are settled
    here: such an id is never asked about, and a name read out of the file for
    one is passed over.
    """
    named = RESERVED_NAMES.get(user_id)
    if named:
        return named
    return BUILTIN_AUTHOR_NAME if user_id < 0 else ""


class AuthorCache:
    """The user ids this program already knows the name for.

    Read once from ``local_assets.tdx`` beside the settings file, written when
    something new has been learned.  Reading and writing never raise: a file that
    is not there yet is an empty cache, and a file that cannot be read or written
    leaves the reason in :attr:`broken` for the window to repeat.
    """

    def __init__(self, where: Path | None = None) -> None:
        self.where = where or authors_file()
        #: why the file could not be read or written, empty when it could
        self.broken = ""
        self._names: dict[int, tuple[str, int]] = {}
        self.load()

    def load(self) -> int:
        """Read the file again; returns how many names it holds."""
        self._names = {}
        self.broken = ""
        if not self.where.is_file():
            return 0
        try:
            data = self.where.read_bytes()
        except OSError as exc:
            self.broken = f"CDP Explorer could not read its author names: {exc}"
            return 0
        if data.startswith(GAME_TDX_MAGIC):
            self.broken = (
                f"{self.where} is Trainz's own user table, not CDP Explorer's; "
                "delete it or move it out of the way"
            )
            return 0
        for user_id, profile_id, name in read_records(data):
            # an id with a name of its own already is not an account to remember
            if not reserved_name(user_id):
                self._names[user_id] = (name, profile_id)
        return len(self._names)

    def name(self, user_id: int) -> str:
        """The account name known for ``user_id``, or nothing when none is."""
        found = self._names.get(user_id)
        return found[0] if found else ""

    def add(self, user_id: int, name: str, profile_id: int = 0) -> None:
        """Remember that ``user_id`` belongs to ``name``.

        An id with a name of its own is not remembered, so a stray answer about
        ``#-1`` never lands in the file next to the name this program uses.
        """
        if name and not reserved_name(user_id):
            self._names[user_id] = (name, profile_id)

    def save(self) -> None:
        """Write every name known, all at once, in place of what was there."""
        self.broken = ""
        payload = b"".join(
            pack_record(user_id, profile_id, name)
            for user_id, (name, profile_id) in self._names.items()
        )
        try:
            self.where.parent.mkdir(parents=True, exist_ok=True)
            # written beside the file and moved over it, so a program that stops
            # halfway leaves the previous names intact rather than a half file
            temporary = self.where.with_suffix(self.where.suffix + ".tmp")
            temporary.write_bytes(payload)
            temporary.replace(self.where)
        except OSError as exc:
            self.broken = f"CDP Explorer could not write its author names: {exc}"

    def clear(self) -> None:
        """Forget every name and delete the file: the cache starts fresh."""
        self._names = {}
        self.broken = ""
        try:
            self.where.unlink(missing_ok=True)
        except OSError as exc:
            self.broken = f"CDP Explorer could not delete its author names: {exc}"

    def __len__(self) -> int:
        return len(self._names)

    def __contains__(self, user_id: object) -> bool:
        return user_id in self._names


# ---------------------------------------------------------------------------
# the record stream: see tdx-format.md
# ---------------------------------------------------------------------------
#: both numbers in a record are stored as 32 bits, which leaves room for the
#: negative ids Trainz's own assets carry: ``#-1`` is the account of every
#: built-in asset, and the page answers for it
_INT32_TOP = 0x8000_0000


def _as_stored(value: int) -> int:
    """A number of this program, as the 32 bits a record holds."""
    return value & 0xFFFF_FFFF


def _as_read(value: int) -> int:
    """Those 32 bits back again, negative when the top bit is set."""
    return value - 0x1_0000_0000 if value >= _INT32_TOP else value


def pack_record(user_id: int, profile_id: int, name: str) -> bytes:
    """One name, as Trainz writes it: length, the name, a NUL, two numbers."""
    encoded = name.encode("utf-8")
    if not encoded:
        raise ValueError("a name of nothing at all is not a record")
    return (
        struct.pack("<I", len(encoded) + 1)
        + encoded
        + b"\x00"
        + struct.pack("<II", _as_stored(profile_id), _as_stored(user_id))
    )


def read_records(data: bytes):
    """The records in a name table, as ``(user_id, profile_id, name)``.

    Walked rather than parsed whole, because a file that was cut short or written
    by something else still gives up the records in front of the trouble, exactly
    as the game's own reader does: the walk stops at the first record whose length
    does not add up.
    """
    offset = 0
    while offset + 12 <= len(data):
        name_length = struct.unpack_from("<I", data, offset)[0]
        end = offset + 4 + name_length + 8
        if name_length < 1 or end > len(data):
            break
        raw = data[offset + 4:offset + 4 + name_length]
        if not raw.endswith(b"\x00"):
            break
        profile_id, user_id = struct.unpack_from("<II", data, offset + 4 + name_length)
        name = raw[:-1].decode("utf-8", errors="replace")
        if name:
            # both numbers back the way this program counts them, so the id of
            # a built-in asset comes out as the negative one its kuid says
            yield _as_read(user_id), _as_read(profile_id), name
        offset = end


# ---------------------------------------------------------------------------
# asking the server
# ---------------------------------------------------------------------------
def lookup(
    user_id: int,
    *,
    timeout: float = LOOKUP_TIMEOUT,
    opener=urllib.request.urlopen,
) -> tuple[str, int] | None:
    """The account behind ``user_id``: ``(name, profile id)``, or None.

    None is the server's "NOT FOUND" as much as a reply with nothing in it, and
    both mean the listing keeps showing the number.  A request that cannot be
    made - no route, no answer, a timeout - raises instead, because that is not
    an answer about the account.
    """
    query = urllib.parse.urlencode(
        {"SearchCriteria": user_id, "SearchType": SEARCH_BY_USER_ID}
    )
    request = urllib.request.Request(f"{PROFILE_URL}?{query}", headers={"User-Agent": USER_AGENT})
    # the timeout is named, because the second thing urlopen takes is a body to
    # post, and a number in that place is a request that dies inside http.client
    with opener(request, timeout=timeout) as response:
        body = response.read().decode("utf-8", errors="replace")
    return parse_reply(body, user_id)


def parse_reply(text: str, user_id: int | None = None) -> tuple[str, int] | None:
    """The name in a profile page, or None when it says NOT FOUND.

    The page is not JSON: a status number, then one record per block of braces,
    each line a word and a value, the value quoted when it has a space in it.
    A record without a username - the NOT FOUND case - is no name, and neither is
    a block that answers about some other id than ``user_id``, which is what the
    page sometimes does when a number belongs to nothing.
    """
    for record in _records(text):
        name = record.get("username", "").strip()
        if not name:
            continue
        try:
            found = int(record.get("userid", ""))
            profile_id = int(record.get("profileid", "0"))
        except ValueError:
            continue
        if user_id is not None and found != user_id:
            continue
        return name, profile_id
    return None


def _records(text: str) -> list[dict[str, str]]:
    """The blocks of braces in a reply, each as its keys and values."""
    records: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line == "{":
            current = {}
        elif line == "}":
            if current is not None:
                records.append(current)
            current = None
        elif current is not None:
            key, _, value = line.partition(" ")
            value = value.strip()
            if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
                value = value[1:-1]
            current[key] = value
    return records


def authors_file() -> Path:
    """Where the known names are kept: beside the settings, same folder.

    Found through the settings file rather than the folder itself, so one place
    decides where this program keeps its own files - and one test fixture moves
    both of them out of the way.
    """
    return settings_file().parent / AUTHORS_NAME

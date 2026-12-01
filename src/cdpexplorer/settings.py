"""What the program remembers about itself between one run and the next.

One small JSON file in the folder the program keeps its own files in:
``%APPDATA%\\CDPExplorer\\settings.json`` on Windows,
``~/.config/CDPExplorer/settings.json`` elsewhere.  One file rather than one
per setting, because it is all one person's preferences and one place is one
thing to look at, edit or delete.

Reading and writing never raise: no file yet is an empty set of settings, and
a file that cannot be read or written leaves the reason in ``broken`` for the
window to show in its status bar.

The file is written as it is read, plus whatever is asked for: keys this
version does not know about are kept rather than dropped, so a settings file
written by a newer build still says what it said when this one opens it again.
"""

from __future__ import annotations

import json
from pathlib import Path

from .paths import config_dir

__all__ = [
    "SETTINGS_NAME",
    "Settings",
    "settings_file",
]

#: the settings' own file, named after what is in it
SETTINGS_NAME = "settings.json"

#: what an extracted asset's file is called: which of the asset's details go
#: into the name, and in what order
PART_NONE = "(none)"
PART_CHOICES = ("KUID", "build", "username", PART_NONE)

#: the name pattern used when nothing else is asked for: the kuid on its own
DEFAULT_PATTERN = "$kuid"

_DEFAULTS = {
    # the pattern an extracted asset's file is named by
    "file_name_pattern": DEFAULT_PATTERN,
    # write the name with underscores instead of spaces
    "file_use_underscores": False,
    # name an asset by its kuid2 form, which carries the version too
    "file_use_kuid2": False,
    # write an unpacked asset's settings as the text form, ``config.txt``, rather
    # than as the ``config.chump`` the game keeps on disk.  Off: the tags are
    # what the game reads back, and the text is for a person editing them
    "unpack_config_text": False,
    # ask Auran what account each author id belongs to, and remember the answers
    # in local_assets.tdx; off until the first run is asked and answers, which is
    # what turns it on the first time.  It stays off for anybody who says no, and
    # for anybody whose settings file never recorded an answer
    "resolve_authors": False,
    # the main window's size, so it opens as big as it was left: the size it
    # had when it was not maximized, whichever way it was closed
    "window_width": 0,
    "window_height": 0,
    # and whether it was maximized when it was last closed
    "window_maximized": False,
}


class Settings:
    """The handful of things worth remembering, read once and written on changes.

    A setting is a name and a value; ``get`` answers with what was asked for
    rather than raising when there is none, so the caller says what it would
    do anyway::

        settings = Settings()
        settings.get("file_use_underscores", False)
        False

    By default the file is read from and written to :func:`settings_file`;
    pass ``where`` to keep it somewhere else, which is how the tests avoid
    writing in your settings folder.
    """

    def __init__(self, where: Path | None = None) -> None:
        self.where = where or settings_file()
        #: why the file could not be read or written, empty when it could
        self.broken = ""
        self._values = self._read()

    def get(self, name: str, default=None, *, as_: type | None = None):
        """The value of ``name``, or ``default`` if nothing remembers it.

        Pass ``as_`` for the kind of value that was asked for - ``bool``, say
        - and a value of any other kind counts as nothing remembering it.  A
        settings file is a text file somebody can edit by hand, so
        ``"file_use_underscores": "yes please"`` is a mistake rather than a
        decision, and the caller would otherwise have to take a string for a
        boolean simply because a non-empty string is true.
        """
        if name not in self._values:
            return _DEFAULTS.get(name, default)
        value = self._values[name]
        if as_ is None or _answers_for(value, as_):
            return value
        return _DEFAULTS.get(name, default)

    def remembers(self, name: str) -> bool:
        """Does the file say anything about ``name``, whatever the value?

        A default is not a decision.  This is how the window tells a setting
        somebody settled - in the settings box, or by answering a question - from
        one it has only ever read out of the defaults, which is the difference
        between a first run and a second one.
        """
        return name in self._values

    def set(self, name: str, value) -> None:
        """Remember ``value`` for ``name``, and write the file.

        Writing the whole file each time is enough for a handful of settings,
        and it means a program that stops halfway through has written
        everything it knew rather than part of one change.
        """
        if self._values.get(name) == value:
            return
        self._values[name] = value
        self._save()

    @property
    def file_name_pattern(self) -> str:
        """The pattern an exported asset's name is built from.

        Text with placeholders - ``$kuid``, ``$username``, ``$build`` - written
        into it; blank counts as the default, since a name of nothing at all
        is not a name.
        """
        pattern = self.get("file_name_pattern", as_=str)
        return pattern.strip() if pattern.strip() else DEFAULT_PATTERN

    @file_name_pattern.setter
    def file_name_pattern(self, pattern: str) -> None:
        self.set("file_name_pattern", (pattern or "").strip() or DEFAULT_PATTERN)

    @property
    def use_underscores(self) -> bool:
        return bool(self.get("file_use_underscores", as_=bool))

    @use_underscores.setter
    def use_underscores(self, value: bool) -> None:
        self.set("file_use_underscores", bool(value))

    @property
    def use_kuid2(self) -> bool:
        return bool(self.get("file_use_kuid2", as_=bool))

    @use_kuid2.setter
    def use_kuid2(self, value: bool) -> None:
        self.set("file_use_kuid2", bool(value))

    @property
    def config_as_text(self) -> bool:
        """Whether an unpacking writes an asset's settings as ``config.txt``.

        Unchecked, they come out as ``config.chump`` - the tags as the game
        stores them.  Checked, they come out as the text a person can read and
        edit, which is what the game's own editing folders hold.
        """
        return bool(self.get("unpack_config_text", as_=bool))

    @config_as_text.setter
    def config_as_text(self, value: bool) -> None:
        self.set("unpack_config_text", bool(value))

    @property
    def resolve_authors(self) -> bool:
        """Whether to ask what account each author id belongs to."""
        return bool(self.get("resolve_authors", as_=bool))

    @resolve_authors.setter
    def resolve_authors(self, value: bool) -> None:
        self.set("resolve_authors", bool(value))

    def _read(self) -> dict:
        self.broken = ""
        if not self.where.is_file():
            return {}
        try:
            written = json.loads(self.where.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            self.broken = f"CDP Explorer could not read its settings: {exc}"
            return {}
        if not isinstance(written, dict):
            self.broken = "the settings file is not in the shape CDP Explorer expects"
            return {}
        return dict(written)

    def _save(self) -> None:
        self.broken = ""  # what the last read said is not this write's business
        try:
            self.where.parent.mkdir(parents=True, exist_ok=True)
            self.where.write_text(
                json.dumps(self._values, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
        except OSError as exc:
            self.broken = f"CDP Explorer could not save its settings: {exc}"


def settings_file() -> Path:
    """Where the settings are kept: ``settings.json`` in the settings folder."""
    return config_dir() / SETTINGS_NAME


def _answers_for(value, as_: type) -> bool:
    """Does ``value`` count as an instance of ``as_``?"""
    if as_ is bool:
        return isinstance(value, bool)
    if as_ in (int, float):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, as_)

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
    "SavePolicyKey",
    "Settings",
    "settings_file",
]

#: the settings' own file, named after what is in it
SETTINGS_NAME = "settings.json"

#: what an extracted asset's file is called: which of the asset's details go
#: into the name, and in what order
PART_NONE = "(none)"
PART_CHOICES = ("KUID", "build", "username", PART_NONE)

_DEFAULTS = {
    # the three parts of an exported asset's file name, in order
    "file_name_parts": ["KUID", PART_NONE, PART_NONE],
    # write those parts with underscores instead of spaces
    "file_use_underscores": False,
    # name an asset by its kuid2 form, which carries the version too
    "file_use_kuid2": False,
    # what to do when the file is already there: rename, overwrite or skip
    "file_save_policy": "rename",
    # the main window's size, so it opens as big as it was left
    "window_width": 0,
    "window_height": 0,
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
    def file_name_parts(self) -> list[str]:
        """The three parts of an exported asset's name, always three of them."""
        parts = self.get("file_name_parts", as_=list) or []
        parts = [part for part in parts if part in PART_CHOICES]
        parts = (parts + [PART_NONE, PART_NONE, PART_NONE])[:3]
        # a name of nothing at all is not a name; the kuid always says something
        if all(part == PART_NONE for part in parts):
            parts[0] = "KUID"
        return parts

    @file_name_parts.setter
    def file_name_parts(self, parts: list[str]) -> None:
        self.set("file_name_parts", list(parts)[:3])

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
    def save_policy(self) -> str:
        """``rename``, ``overwrite`` or ``skip``, as the settings file spells it."""
        policy = self.get("file_save_policy", as_=str)
        return policy if policy in _POLICIES else "rename"

    @save_policy.setter
    def save_policy(self, value: str) -> None:
        self.set("file_save_policy", value if value in _POLICIES else "rename")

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


_POLICIES = ("rename", "overwrite", "skip")


class SavePolicyKey:
    """The names the settings file uses for the save policy, for one place to look."""

    RENAME = "rename"
    OVERWRITE = "overwrite"
    SKIP = "skip"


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

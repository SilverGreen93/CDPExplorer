"""The file name an extracted asset gets.

The settings say which of an asset's details go into its name and in what
order - the kuid, the Trainz build, the username - and this turns those
choices into one file name any system can store.  Anything Windows would
refuse is replaced with a space, so a name written on one machine still opens
on another.

:class:`NameStyle` holds the choices on their own, away from the settings file,
so the command line can be told them with a switch and a dialog can name a
sample asset without touching anybody's settings.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .asset import Asset
from .settings import PART_NONE, Settings

__all__ = ["NameStyle", "export_name", "safe_name"]

#: characters Windows will not take in a file name, and the path separator
#: from anywhere else: every one of them becomes a space
_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

#: a name may not end in a dot or a space on Windows, either
_TRAILING = re.compile(r"[ .]+$")


def safe_name(text: str) -> str:
    """``text`` with everything a file name cannot hold replaced by spaces."""
    cleaned = _ILLEGAL.sub(" ", text).strip()
    return _TRAILING.sub("", cleaned).strip()


@dataclass
class NameStyle:
    """How to name an extracted asset: which parts, joined how."""

    #: which of an asset's details go into the name, and in what order
    parts: list[str] = field(default_factory=lambda: ["KUID", PART_NONE, PART_NONE])
    #: join those parts with underscores rather than spaces
    use_underscores: bool = False
    #: write the kuid in its kuid2 form, which carries the version too
    use_kuid2: bool = False

    @classmethod
    def from_settings(cls, settings: Settings) -> "NameStyle":
        """The style the settings file asks for."""
        return cls(
            parts=settings.file_name_parts,
            use_underscores=settings.use_underscores,
            use_kuid2=settings.use_kuid2,
        )

    def normalized(self) -> "NameStyle":
        """A copy that is sure to produce a usable name."""
        parts = [part for part in self.parts if part != PART_NONE]
        if not parts:
            parts = ["KUID"]
        return NameStyle(parts, self.use_underscores, self.use_kuid2)


def export_name(asset: Asset, base_dir: str | Path, style: NameStyle | Settings) -> Path:
    """Where one asset goes when it is extracted into ``base_dir``.

    The name is built from the parts the style asks for - ``KUID``, ``build``,
    ``username`` - joined with spaces (or underscores when asked for).  The
    ``.cdp`` extension is left off, and so is whatever the save policy wants
    appended: :func:`cdpexplorer.chump.write_asset` adds both.
    """
    if isinstance(style, Settings):
        style = NameStyle.from_settings(style)
    style = style.normalized()

    pieces = [safe_name(_piece(part, asset, style)) for part in style.parts]
    name = " ".join(piece for piece in pieces if piece).strip()
    if style.use_underscores:
        name = name.replace(" ", "_")

    if not name:
        # every chosen part was empty for this asset: the kuid still says something
        name = safe_name(asset.kuid.as_kuid2_string()) or "asset"
    return Path(base_dir) / name


def _piece(part: str, asset: Asset, style: NameStyle) -> str:
    """The text one chosen part contributes."""
    if part == "build":
        return asset.trainz_build_text
    if part == "username":
        return asset.username
    # The kuid, in whichever form was asked for.  Written out in angle brackets
    # and then stripped of them, this is how the old tool spelled it:
    # "<kuid:393457:13>" becomes "kuid 393457 13", and its kuid2 form gains the
    # version, "kuid2 393457 13 0".
    if style.use_kuid2:
        return asset.kuid.as_kuid2_string()
    return asset.kuid.as_string()

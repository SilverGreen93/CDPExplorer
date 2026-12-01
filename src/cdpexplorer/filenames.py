"""The file name an extracted asset gets.

A name is either a pattern - text with ``$kuid``, ``$username`` and ``$build``
written into it, each standing for that detail of the asset - or the older
list of parts, joined with spaces, which is what the command line's
``--name-parts`` says.  Either way this turns the choice into one file name
any system can store: anything Windows would refuse becomes a space, so a
name written on one machine still opens on another.

:class:`NameStyle` holds the choices on their own, away from the settings file,
so the command line can be told them with a switch and a dialog can name a
sample asset without touching anybody's settings.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .asset import Asset
from .settings import DEFAULT_PATTERN, PART_NONE, Settings

__all__ = ["DEFAULT_PATTERN", "NameStyle", "PLACEHOLDERS", "export_name", "safe_name"]

#: characters Windows will not take in a file name, and the path separator
#: from anywhere else: every one of them becomes a space
_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

#: a name may not end in a dot or a space on Windows, either
_TRAILING = re.compile(r"[ .]+$")

#: the words a pattern may use, each standing for one detail of the asset
PLACEHOLDERS = ("$kuid", "$username", "$build")

#: a known placeholder name, and not one run over into a longer word:
#: "$kuid_" is the kuid then a text underscore, "$kuid2" is nobody's placeholder
#: and stands as typed
_DOLLAR = re.compile(r"\$(?:username|build|kuid)(?![A-Za-z0-9])")


def safe_name(text: str) -> str:
    """``text`` with everything a file name cannot hold replaced by spaces."""
    cleaned = _ILLEGAL.sub(" ", text).strip()
    return _TRAILING.sub("", cleaned).strip()


@dataclass
class NameStyle:
    """How to name an extracted asset: a pattern, or which parts and how joined."""

    #: which of an asset's details go into the name, and in what order;
    #: used only when ``pattern`` is empty, which is how the command line works
    parts: list[str] = field(default_factory=lambda: ["KUID", PART_NONE, PART_NONE])
    #: join those parts with underscores rather than spaces
    use_underscores: bool = False
    #: write the kuid in its kuid2 form, which carries the version too
    use_kuid2: bool = False
    #: text with placeholders written into it, e.g. ``$kuid_$username``
    pattern: str = ""

    @classmethod
    def from_settings(cls, settings: Settings) -> "NameStyle":
        """The style the settings file asks for."""
        return cls(
            use_underscores=settings.use_underscores,
            use_kuid2=settings.use_kuid2,
            pattern=settings.file_name_pattern,
        )

    def normalized(self) -> "NameStyle":
        """A copy that is sure to produce a usable name."""
        pattern = self.pattern.strip()
        parts = [part for part in self.parts if part != PART_NONE]
        if not pattern and not parts:
            parts = ["KUID"]  # a name of nothing at all is not a name
        return NameStyle(parts, self.use_underscores, self.use_kuid2, pattern)


def export_name(asset: Asset, base_dir: str | Path, style: NameStyle | Settings) -> Path:
    """Where one asset goes when it is extracted into ``base_dir``.

    With a pattern, each placeholder - ``$kuid``, ``$username``, ``$build`` -
    stands for that detail of the asset and everything else is written as it
    was typed.  Without one, the parts are joined with spaces (or underscores
    when asked for), the way the command line's ``--name-parts`` says.  The
    ``.cdp`` extension is left off, and so is whatever the save policy wants
    appended: :func:`cdpexplorer.chump.write_asset` adds both.
    """
    if isinstance(style, Settings):
        style = NameStyle.from_settings(style)
    style = style.normalized()

    if style.pattern:
        name = safe_name(_fill(style.pattern, asset, style))
    else:
        pieces = [safe_name(_piece(part, asset, style)) for part in style.parts]
        name = " ".join(piece for piece in pieces if piece).strip()
    if style.use_underscores:
        name = name.replace(" ", "_")

    if not name:
        # every placeholder was empty for this asset: the kuid still says something
        name = safe_name(asset.kuid.as_kuid2_string()) or "asset"
    return Path(base_dir) / name


def _fill(pattern: str, asset: Asset, style: NameStyle) -> str:
    """The pattern with each placeholder replaced; anything else stands.

    What a placeholder stands for is cleaned on its own first: the kuid is
    written in angle brackets - ``<kuid:393457:13>`` - and ``safe_name`` is
    what turns that into the spellable "kuid 393457 13".
    """
    words = {
        "$kuid": safe_name(_piece("KUID", asset, style)),
        "$username": safe_name(asset.username),
        "$build": safe_name(asset.trainz_build_text),
    }
    return _DOLLAR.sub(lambda m: words[m.group(0)], pattern)


def _piece(part: str, asset: Asset, style: NameStyle) -> str:
    """The text one chosen part contributes."""
    if part == "build":
        return asset.trainz_build_text
    if part == "username":
        return asset.username
    # The kuid, in whichever form was asked for.  Written out in angle brackets
    # and then stripped of them, this is how the old tool spelled it:
    # "<kuid:393457:13>" becomes "kuid 393457 13", and its kuid2 form gains the
    # version, "kuid2 393457 13 0".  A negative user id is the exception the
    # kuid itself makes: it is spelled short either way, so its name stays
    # "kuid -12468239 123" with the tick on as with it off.
    if style.use_kuid2:
        return asset.kuid.as_kuid2_string()
    return asset.kuid.as_string()

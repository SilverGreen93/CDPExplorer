"""One asset of a CDP file: what the listing shows and what gets extracted.

An asset is read out of the ``assets`` container of a CDP file, where each
asset gets a sub-container named after its kuid holding a copy of that
asset's config.txt.  Only the handful of tags a listing needs are kept;
everything else (meshes, textures, the rest of the config) stays in the file,
and :attr:`tag_offset` and :attr:`tag_size` point back at it so an asset can
be written out again without reading the file twice.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .authors import reserved_name
from .kuid import Kuid

__all__ = [
    "Asset",
    "COLUMNS",
    "GRID_COLUMNS",
    "DEFAULT_TRAINS_BUILD",
    "COL_KUID",
    "COL_USERNAME",
    "COL_AUTHOR",
    "COL_KIND",
    "COL_CLASS",
    "COL_BUILD",
    "COL_REGION",
    "COL_ERA",
    "COL_DESCRIPTION",
    "COL_FILENAME",
]

#: what Trainz assumes for an asset that never says which build it was made for
DEFAULT_TRAINS_BUILD = 1.3


@dataclass
class Asset:
    """The tags a CDP listing shows for one asset.

    The defaults are the values Trainz itself uses when a tag is missing, so
    a listing says something sensible for a bare or ``secret`` asset: no
    username of its own means the asset's ``asset-filename`` is used instead,
    and failing that it is called ``Untitled``.
    """

    kuid: Kuid = field(default_factory=Kuid)
    username: str = "Untitled"
    #: the account name behind the kuid's user id, when something knows it: the
    #: Author column shows this instead of the bare number
    author_name: str = ""
    kind: str = ""
    category_class: str = ""
    trainz_build: float = DEFAULT_TRAINS_BUILD
    category_region: str = ""
    category_era: str = ""
    description: str = ""
    #: the CDP this asset was read out of
    source: Path = Path()
    #: what that file's own header says it is: a CMPA archive's version and the
    #: Trainz build that wrote it, ``v1, b3.3``.  Empty for a CDP, whose header
    #: holds nothing worth showing; the tree writes it after the file's name
    file_note: str = ""
    #: where the asset's container starts in that file, and how long it is,
    #: length field included: what to copy to write the asset out again
    tag_offset: int = 0
    tag_size: int = 0
    #: the name of the asset's container, which the file spells as a kuid;
    #: what the game matches a search against
    container_name: str = ""
    #: every file the asset carries, in the order the file lists them, with
    #: any folders written as path parts: "lxd2_shadow/black.tga"
    contents: list[str] = field(default_factory=list)

    def set_trainz_build(self, build: float | str) -> None:
        """Record which Trainz build the asset was made for.

        The tag is usually a float, but some files write it as an int and a
        few write it as text, so all three arrive here.
        """
        if isinstance(build, str):
            self.trainz_build = _build_number(build)
        else:
            self.trainz_build = float(build)

    @property
    def trainz_build_text(self) -> str:
        """The build with one decimal, the way the listing and file names show it."""
        return f"{self.trainz_build:.1f}"

    @property
    def kuid_text(self) -> str:
        """The kuid as the listing shows it: ``<kuid:...>`` or ``<kuid2:...>``."""
        return self.kuid.as_string()

    @property
    def author_text(self) -> str:
        """Who made the asset: the account name if one is known, else its id.

        The author of an asset is the user id half of its kuid, so an asset made
        by the same person as another shares that column with it, and a kuid2
        whose version says nothing new still names the same author.  The ``#`` in
        front of the number marks it out as somebody's id rather than the id of
        the asset, and it is what is shown until a server says the name behind
        that id - ``VVMM`` for ``#474195``.

        Four ids need no server and no setting, because they were never
        accounts: ``#0`` is an asset with nobody written after it and shows as
        ``-``, ``#-2`` is Trainz's own word for a maker it does not know, and
        every other negative id - ``#-1`` on every built-in asset, and the
        overflowed ones a broken kuid carries - is one of Auran's own files.
        """
        return self.author_name or reserved_name(self.kuid.user_id) or f"#{self.kuid.user_id}"

    def row(self) -> list[str]:
        """The asset as one listing row, in column order."""
        return [
            self.kuid_text,
            self.username,
            self.author_text,
            self.kind,
            self.category_class,
            self.trainz_build_text,
            self.category_region,
            self.category_era,
            self.description,
            str(self.source),
        ]

    def grid_row(self) -> list[str]:
        """The asset as the window's grid shows it: a row without Filename."""
        return self.row()[:COL_FILENAME]

    def what_it_says(self) -> tuple[str, ...]:
        """What the asset's own config says about it, in the listing's order.

        Two assets with the same kuid are meant to be one and the same asset, so
        the answer to whether they really are is the rest of the row: another
        username, kind, class, build, region, era or description makes the two
        copies different things wearing one kuid.  Three things are left out on
        purpose.  The kuid is the identity being compared; the pack is left out
        because two packs carrying one kuid is the point of the comparison, not
        a difference between the assets; and the author is left out because it is
        the user id half of the kuid, so it agrees whatever a name lookup has or
        has not found for it.
        """
        return (
            self.username,
            self.kind,
            self.category_class,
            self.trainz_build_text,
            self.category_region,
            self.category_era,
            self.description,
        )


#: the columns a listing has, in order
COLUMNS = ("KUID", "Username", "Author", "Kind", "Class", "Build", "Region", "Era", "Description", "Filename")

#: the columns a row is read back by, in the order of the column names above
COL_KUID, COL_USERNAME, COL_AUTHOR, COL_KIND, COL_CLASS, COL_BUILD, COL_REGION, COL_ERA, COL_DESCRIPTION, COL_FILENAME = range(len(COLUMNS))

#: the columns the window's grid has: the listing without Filename, because
#: the file tree down the left already says which pack an asset came from
GRID_COLUMNS = COLUMNS[:COL_FILENAME]

_BUILD_NUMBER_START = re.compile(r"[+-]?\d*\.?\d+")


def _build_number(text: str) -> float:
    """The leading number in a ``trainz-build`` tag, or 0 when there is none."""
    match = _BUILD_NUMBER_START.search(text.strip())
    return float(match.group()) if match else 0.0

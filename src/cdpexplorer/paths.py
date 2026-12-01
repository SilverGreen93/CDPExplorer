"""The name of this program, and where it keeps the files a person can change.

Free of Qt so the rest of the package (and the CLI) can ask where things are
without a window.  Everything kept here is one person's own: the settings this
program writes about itself (:mod:`cdpexplorer.settings`), the packs it was last
asked to open (:mod:`cdpexplorer.recent`) and the account names it has learned
for author ids (:mod:`cdpexplorer.authors`), in the same folder so that one place
is one thing to look at, edit or delete.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

__all__ = ["APP_NAME", "config_dir"]

#: the name as it is typed, and so spelled without a space: it is the folder
#: below, the exe and the package.  The name a person reads is spelled
#: "CDP Explorer", with a space, and lives with the other display strings in
#: ``gui/resources.py``.
APP_NAME = "CDPExplorer"


def config_dir() -> Path:
    """The directory this program's own settings live in.

    Where each system expects them: ``%APPDATA%\\CDPExplorer`` on Windows,
    ``~/.config/CDPExplorer`` elsewhere.  Nothing is created here, since most
    of the time the answer is only used to look something up, and a program
    that leaves an empty directory behind after being run once has done
    something rude.
    """
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA")
        home = Path(base) if base else Path.home() / "AppData" / "Roaming"
    else:
        base = os.environ.get("XDG_CONFIG_HOME")
        home = Path(base) if base else Path.home() / ".config"
    return home / APP_NAME

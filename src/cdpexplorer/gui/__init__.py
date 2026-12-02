"""The PyQt6 front end: a window listing the assets of one or more CDP files.

The pieces are split so each can be read on its own:

``resources.py``        the app's own strings, and its icon
``table.py``            the listing: columns, selection, the two filters
``window.py``           the window: menus, drag & drop, status bar
``open.py``             reading packs in, in a worker thread
``extract.py``          writing assets out, in a worker thread
``unpack.py``           writing the files inside the assets out, in a worker thread
``settings_dialog.py``  how an extracted asset's file is named
``statistics.py``       the graphs of what the opened assets are made of
``filter.py``           the "Filter content:" box above the listing
``tree.py``             the tree of opened files, with its "Filter files:" box

The packs themselves are read by :mod:`cdpexplorer.chump`, which hands a CMPA
archive to :mod:`cdpexplorer.cmpa` and knows nothing about Qt; this package
only draws.

``run_gui`` is what the ``cdpexplorer-gui`` script and the GUI exe call; paths
named on the command line are read straight away.
"""

from __future__ import annotations

import sys

from PyQt6.QtWidgets import QApplication

from .resources import APP_NAME, APP_TITLE, DISPLAY_NAME, window_icon
from .window import CdpWindow

__all__ = ["APP_NAME", "APP_TITLE", "DISPLAY_NAME", "CdpWindow", "main", "run_gui"]


def run_gui(paths: list[str] | None = None) -> int:
    """Launch the GUI. Returns the process exit code."""
    app = QApplication.instance() or QApplication(sys.argv[:1])
    icon = window_icon()
    if icon:
        app.setWindowIcon(icon)
    window = CdpWindow(paths)
    window.show()
    return app.exec()


def main(argv: list[str] | None = None) -> int:
    """Entry point for the ``cdpexplorer-gui`` script."""
    if argv is None:
        argv = sys.argv[1:]
    return run_gui(argv)


if __name__ == "__main__":
    sys.exit(run_gui())

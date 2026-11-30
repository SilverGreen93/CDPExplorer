"""PyInstaller entry point for the GUI exe (CDPExplorer.exe).

Built with --windowed (GUI subsystem) so double-clicking the exe opens the
listing without a terminal flashing first.  Packs named on the command line are
read straight away, which is what "Open with CDP Explorer" and a file
association both do.
"""

import sys
from pathlib import Path

if __name__ == "__main__":
    # when run from the source tree without installing, make src/ importable
    _src = Path(__file__).resolve().parent / "src"
    if _src.is_dir() and str(_src) not in sys.path:
        sys.path.insert(0, str(_src))

    from cdpexplorer.gui import run_gui

    sys.exit(run_gui(sys.argv[1:]))

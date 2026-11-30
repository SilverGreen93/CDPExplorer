"""PyInstaller entry point for the CLI exe (CDPExplorerCli.exe).

Built with --console so stdout and stderr are attached to the terminal: the
listings are meant to be piped, and a windowed exe cannot write to a terminal
at all.  Use CDPExplorer.exe for the listing window.
"""

import sys
from pathlib import Path

if __name__ == "__main__":
    # when run from the source tree without installing, make src/ importable
    _src = Path(__file__).resolve().parent / "src"
    if _src.is_dir() and str(_src) not in sys.path:
        sys.path.insert(0, str(_src))

    from cdpexplorer.cli import main

    if not sys.argv[1:]:
        print('Usage: CDPExplorerCli.exe "test.cdp"                       (extracts beside the pack, lists on stdout)')
        print('       CDPExplorerCli.exe "test.cdp" -o "D:\\temp"           (extracts to D:\\temp)')
        print('       CDPExplorerCli.exe "test.cdp" -d "test.csv" -k "kuids.txt"')
        print('       CDPExplorerCli.exe "test.cdp" -n                    (lists only)')
        print("       Run with -h for all the switches.  Use CDPExplorer.exe for the window.")
        sys.exit(1)

    sys.exit(main(sys.argv[1:]))

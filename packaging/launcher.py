"""Entry script for the packaged app (PyInstaller)."""
import sys

from kirinuki.__main__ import main

if __name__ == "__main__":
    sys.exit(main())

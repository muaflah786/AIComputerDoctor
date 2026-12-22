"""Double-click launcher for AI Computer Doctor (runs without a console window)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from aicd.__main__ import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())

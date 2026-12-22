"""Test package. The fake Windows system in fakes.py is used on any machine, so checks are selected
as on Windows."""
import os

os.environ.setdefault("AICD_PLATFORM", "windows")

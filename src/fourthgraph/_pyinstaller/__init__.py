"""Expose the 4thGraph native-build hooks to PyInstaller."""
from pathlib import Path


def get_hook_dirs():
    return [str(Path(__file__).resolve().parent)]

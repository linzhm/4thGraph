"""Compatibility import for archived ColorRoot commands."""

from importlib import import_module
from pathlib import Path
import sys


repo_root = str(Path(__file__).resolve().parents[3])
if repo_root not in sys.path:
    sys.path.insert(0, repo_root)

if __name__ != "__main__":
    sys.modules[__name__] = import_module("projects.colorroot.protocol.token")

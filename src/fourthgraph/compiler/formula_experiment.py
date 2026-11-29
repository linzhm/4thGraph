"""Compatibility import for formula.search."""

import sys

from .formula import search as _implementation

sys.modules[__name__] = _implementation

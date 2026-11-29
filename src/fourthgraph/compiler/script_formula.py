"""Compatibility import for formula.source."""

import sys

from .formula import source as _implementation

sys.modules[__name__] = _implementation

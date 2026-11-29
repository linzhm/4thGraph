"""Compatibility import for formula.rewrites."""

import sys

from .formula import rewrites as _implementation

sys.modules[__name__] = _implementation

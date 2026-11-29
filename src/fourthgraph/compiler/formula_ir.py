"""Compatibility import for formula.ir."""

import sys

from .formula import ir as _implementation

sys.modules[__name__] = _implementation

"""Compatibility import for formula.lowering."""

import sys

from .formula import lowering as _implementation

sys.modules[__name__] = _implementation

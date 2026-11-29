"""Compatibility import for script.peephole."""

import sys

from .script import peephole as _implementation

sys.modules[__name__] = _implementation

"""Compatibility import for script.graph."""

import sys

from .script import graph as _implementation

sys.modules[__name__] = _implementation

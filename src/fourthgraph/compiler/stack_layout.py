"""Compatibility import for script.layout."""

import sys

from .script import layout as _implementation

sys.modules[__name__] = _implementation

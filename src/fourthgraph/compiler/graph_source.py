"""Compatibility import for script.source."""

import sys

from .script import source as _implementation

sys.modules[__name__] = _implementation

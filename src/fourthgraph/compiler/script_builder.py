"""Compatibility import for script.builder."""

import sys

from .script import builder as _implementation

sys.modules[__name__] = _implementation

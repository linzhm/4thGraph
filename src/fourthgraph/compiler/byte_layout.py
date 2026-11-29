"""Compatibility import for kernels.byte_layout."""

import sys

from .kernels import byte_layout as _implementation

sys.modules[__name__] = _implementation

"""Compatibility import for kernels.hash_chain."""

import sys

from .kernels import hash_chain as _implementation

sys.modules[__name__] = _implementation

"""Compatibility import for kernels.doubling_window."""

import sys

from .kernels import doubling_window as _implementation

sys.modules[__name__] = _implementation

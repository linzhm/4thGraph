"""Compatibility import for kernels.curve_windows."""

import sys

from .kernels import curve_windows as _implementation

sys.modules[__name__] = _implementation

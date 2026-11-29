"""Compatibility import for kernels.curve_lowering."""

import sys

from .kernels import curve_lowering as _implementation

sys.modules[__name__] = _implementation

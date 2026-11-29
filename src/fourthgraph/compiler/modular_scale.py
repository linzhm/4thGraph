"""Compatibility import for kernels.modular_scale."""

import sys

from .kernels import modular_scale as _implementation

sys.modules[__name__] = _implementation

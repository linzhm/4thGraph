"""Compatibility import for kernels.point_add."""

import sys

from .kernels import point_add as _implementation

sys.modules[__name__] = _implementation

"""Compatibility import for kernels.call_sites."""

import sys

from .kernels import call_sites as _implementation

sys.modules[__name__] = _implementation

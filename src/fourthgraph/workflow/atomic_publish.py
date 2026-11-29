"""Platform-specific, fail-closed no-replace directory publication."""
import ctypes
import os
import sys


def rename_new_directory(source, destination):
    """Publish a directory without ever replacing an existing path.

    Linux and macOS expose exclusive rename primitives; fail closed elsewhere
    or if the system lacks the primitive. Both paths must be on one filesystem.
    """
    if not (sys.platform.startswith('linux') or sys.platform == 'darwin'):
        raise OSError('atomic no-replace directory rename is unsupported on this platform')
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform.startswith('linux'):
        rename = getattr(libc, 'renameat2', None)
        if rename is None:
            raise OSError('atomic no-replace directory rename is unavailable')
        rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
        rename.restype = ctypes.c_int
        # AT_FDCWD, RENAME_NOREPLACE
        result = rename(-100, os.fsencode(source), -100, os.fsencode(destination), 1)
    elif sys.platform == 'darwin':
        rename = getattr(libc, 'renamex_np', None)
        if rename is None:
            raise OSError('atomic no-replace directory rename is unavailable')
        rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
        rename.restype = ctypes.c_int
        # RENAME_EXCL
        result = rename(os.fsencode(source), os.fsencode(destination), 4)
    if result != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(destination))

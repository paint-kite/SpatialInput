"""Single-instance guard for the Windows keyboard process."""

from contextlib import contextmanager
import ctypes
from ctypes import wintypes


DEFAULT_MUTEX_NAME = r"Local\SpatialInput"
_IS_WINDOWS = hasattr(ctypes, "WinDLL")


if _IS_WINDOWS:
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateMutexW.argtypes = (
        wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR,
    )
    _kernel32.CreateMutexW.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.ReleaseMutex.argtypes = (wintypes.HANDLE,)
    _kernel32.ReleaseMutex.restype = wintypes.BOOL


def _create_mutex(name):
    ctypes.set_last_error(0)
    handle = _kernel32.CreateMutexW(None, True, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    return handle, ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS


def _close_handle(handle):
    if not _kernel32.CloseHandle(handle):
        raise ctypes.WinError(ctypes.get_last_error())


def _release_mutex(handle):
    if not _kernel32.ReleaseMutex(handle):
        raise ctypes.WinError(ctypes.get_last_error())


@contextmanager
def keyboard_instance(name=DEFAULT_MUTEX_NAME):
    """Yield whether this process acquired a named, session-local mutex."""
    if not _IS_WINDOWS:
        yield True
        return

    handle, already_exists = _create_mutex(name)
    if already_exists:
        _close_handle(handle)
        yield False
        return

    try:
        yield True
    finally:
        try:
            _release_mutex(handle)
        finally:
            _close_handle(handle)

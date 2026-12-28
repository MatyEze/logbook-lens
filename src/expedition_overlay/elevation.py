"""Tell when Windows keeps the scan hotkey from reaching this process.

Windows delivers no key events to a low-level hook while a window of a more
privileged process has the focus. A game running as administrator therefore
silences the hotkey without any error, unless this tool is elevated as well.

Kept free of Qt, with every Win32 call behind a replaceable probe, so the
decision stays testable without a second, elevated process.
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from typing import Callable, Iterable

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TOKEN_QUERY = 0x0008
_TOKEN_ELEVATION_CLASS = 20


def window_process_id(hwnd: int) -> int:
    """Return the id of the process that owns a window."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.DWORD),
    ]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    process_id = wintypes.DWORD()
    if not user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id)):
        raise ctypes.WinError(ctypes.get_last_error())
    return process_id.value


def process_is_elevated(process_id: int) -> bool:
    """Read the elevation flag from a process token.

    Raises ``PermissionError`` when Windows denies access to the process or
    its token, and another ``OSError`` for every other failure.
    """
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wintypes.BOOL

    process = kernel32.OpenProcess(
        _PROCESS_QUERY_LIMITED_INFORMATION, False, process_id,
    )
    if not process:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(process, _TOKEN_QUERY, ctypes.byref(token)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            # TOKEN_ELEVATION is a structure holding this single DWORD.
            elevated = wintypes.DWORD()
            returned = wintypes.DWORD()
            if not advapi32.GetTokenInformation(
                token, _TOKEN_ELEVATION_CLASS, ctypes.byref(elevated),
                ctypes.sizeof(elevated), ctypes.byref(returned),
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            return bool(elevated.value)
        finally:
            kernel32.CloseHandle(token)
    finally:
        kernel32.CloseHandle(process)


def can_be_outranked(
    *, is_elevated: Callable[[int], bool] = process_is_elevated,
) -> bool:
    """Return whether this process is known to run without elevation.

    The answer holds for the life of the process, so one call is enough. An
    unknown elevation counts as "no": a missed hint is better than a wrong one.
    """
    try:
        return not is_elevated(os.getpid())
    except Exception:  # noqa: BLE001 - an unknown elevation is never reported
        return False


class ElevatedGameWatch:
    """Notice each launch of an elevated game, asking every process only once.

    A process cannot change its elevation, so its verdict is remembered for as
    long as it owns a matching window. Later polls then merely list windows
    and leave the game's process alone.
    """

    def __init__(
        self,
        find_windows: Callable[[], Iterable[int]],
        *,
        process_id_of: Callable[[int], int] = window_process_id,
        is_elevated: Callable[[int], bool] = process_is_elevated,
    ):
        self._find_windows = find_windows
        self._process_id_of = process_id_of
        self._is_elevated = is_elevated
        self._verdicts: dict[int, bool] = {}

    def poll(self) -> bool:
        """Return whether an elevated game appeared since the last poll.

        Every window is judged, since a folder or a browser tab can carry the
        game's title too. Never raises; what cannot be established now is
        looked at again on the next poll.
        """
        try:
            windows = list(self._find_windows())
        except Exception:  # noqa: BLE001 - a failed listing says nothing
            return False
        process_ids: set[int] = set()
        every_owner_known = True
        for hwnd in windows:
            try:
                process_ids.add(self._process_id_of(hwnd))
            except Exception:  # noqa: BLE001 - the window may have just closed
                every_owner_known = False
        # Windows hands old process ids out again, so a verdict must not
        # outlive its process. With an owner missing, though, a remembered
        # game may still be open, and forgetting it would report it twice.
        if every_owner_known:
            self._verdicts = {
                process_id: elevated
                for process_id, elevated in self._verdicts.items()
                if process_id in process_ids
            }
        appeared = False
        for process_id in process_ids - self._verdicts.keys():
            elevated = self._judge(process_id)
            if elevated is None:
                continue
            self._verdicts[process_id] = elevated
            appeared = appeared or elevated
        return appeared

    def _judge(self, process_id: int) -> bool | None:
        """Return the elevation of one process, or ``None`` when unknown."""
        try:
            return self._is_elevated(process_id)
        except PermissionError:
            # Windows guards an elevated process from us; that is the answer.
            return True
        except Exception:  # noqa: BLE001 - the next poll asks again
            return None

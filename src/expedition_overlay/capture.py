"""Locate the Path of Exile client, grab frames and map the reward region.

Window discovery matches the literal substring "path of exile" in the window
title, which the client keeps in every language.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from PySide6.QtCore import QRect
from PySide6.QtGui import QGuiApplication, QImage

from .ocr import RowBand, detect_qimage_reward_cards

WINDOW_TITLE_MARKER = "path of exile"
MIN_REGION_WIDTH_RATIO = 0.05
MIN_REGION_HEIGHT_RATIO = 0.05
_MONITOR_DEFAULTTONEAREST = 2


def _window_title(hwnd) -> str:
    user32 = ctypes.windll.user32
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    title = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, title, len(title))
    return title.value


def _window_client_rect(hwnd) -> QRect | None:
    user32 = ctypes.windll.user32
    client = wintypes.RECT()
    origin = wintypes.POINT(0, 0)
    if not user32.GetClientRect(hwnd, ctypes.byref(client)):
        return None
    if not user32.ClientToScreen(hwnd, ctypes.byref(origin)):
        return None
    width = client.right - client.left
    height = client.bottom - client.top
    if width <= 0 or height <= 0:
        return None
    return _native_rect_to_qt(hwnd, QRect(origin.x, origin.y, width, height))


def path_of_exile_windows() -> list[int]:
    """Return the handle of every visible Path of Exile window.

    A failing Win32 call raises, so that it is never mistaken for "no window".
    """
    if sys.platform != "win32":
        return []
    user32 = ctypes.windll.user32
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL

    candidates: list[int] = []
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    @enum_proc
    def collect(hwnd, _lparam):
        if (
            user32.IsWindowVisible(hwnd)
            and WINDOW_TITLE_MARKER in _window_title(hwnd).casefold()
        ):
            candidates.append(hwnd)
        return True

    user32.EnumWindows(collect, 0)
    return candidates


def path_of_exile_client_rect() -> QRect | None:
    """Return the game's client rect in global coordinates, or ``None``.

    The foreground window wins, so the correct client is used on a multi-boxed
    setup; otherwise any visible Path of Exile window is accepted, which keeps
    the tool working while its own settings window has focus.
    """
    if sys.platform != "win32":
        return None
    try:
        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetClientRect.restype = wintypes.BOOL
        user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        user32.ClientToScreen.restype = wintypes.BOOL

        foreground = user32.GetForegroundWindow()
        if foreground and WINDOW_TITLE_MARKER in _window_title(foreground).casefold():
            return _window_client_rect(foreground)

        for hwnd in path_of_exile_windows():
            rect = _window_client_rect(hwnd)
            if rect is not None:
                return rect
        return None
    except (AttributeError, OSError):
        return None


def _native_rect_to_qt(hwnd: int, rect: QRect) -> QRect:
    """Convert Win32 physical pixels to Qt device-independent coordinates."""
    try:
        user32 = ctypes.windll.user32
        try:
            get_dpi = user32.GetDpiForWindow
            get_dpi.argtypes = [wintypes.HWND]
            get_dpi.restype = wintypes.UINT
            dpi = get_dpi(hwnd)
        except AttributeError:
            dpi = 96
        scale = max(float(dpi or 96) / 96.0, 1.0)
        if scale == 1.0:
            return rect

        class MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.MonitorFromWindow.restype = wintypes.HMONITOR
        user32.GetMonitorInfoW.argtypes = [
            wintypes.HMONITOR, ctypes.POINTER(MONITORINFO),
        ]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        monitor = user32.MonitorFromWindow(hwnd, _MONITOR_DEFAULTTONEAREST)
        info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
        if not monitor or not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return rect
        screens = QGuiApplication.screens()
        if not screens:
            return rect
        native_left, native_top = info.rcMonitor.left, info.rcMonitor.top
        screen = min(
            screens,
            key=lambda candidate: abs(candidate.geometry().left() - native_left)
            + abs(candidate.geometry().top() - native_top),
        )
        screen_rect = screen.geometry()
        return QRect(
            screen_rect.left() + round((rect.left() - native_left) / scale),
            screen_rect.top() + round((rect.top() - native_top) / scale),
            round(rect.width() / scale),
            round(rect.height() / scale),
        )
    except (AttributeError, OSError):
        return rect


def valid_normalized_region(value) -> dict[str, float] | None:
    """Return the stored region only when it is usable as a capture rectangle."""
    if not isinstance(value, dict):
        return None
    try:
        region = {
            key: float(value[key]) for key in ("left", "top", "right", "bottom")
        }
    except (KeyError, TypeError, ValueError):
        return None
    if not (
        0.0 <= region["left"] < region["right"] <= 1.0
        and 0.0 <= region["top"] < region["bottom"] <= 1.0
        and region["right"] - region["left"] >= MIN_REGION_WIDTH_RATIO
        and region["bottom"] - region["top"] >= MIN_REGION_HEIGHT_RATIO
    ):
        return None
    return region


def normalized_region_from_selection(
    selection: QRect, client_rect: QRect,
) -> dict[str, float] | None:
    """Convert a drag selection into a client-relative, resolution-free region."""
    if (
        client_rect.width() <= 0
        or client_rect.height() <= 0
        or selection.width() <= 0
        or selection.height() <= 0
        or not client_rect.contains(selection)
    ):
        return None
    region = {
        "left": (selection.left() - client_rect.left()) / client_rect.width(),
        "top": (selection.top() - client_rect.top()) / client_rect.height(),
        "right": (selection.left() + selection.width() - client_rect.left())
        / client_rect.width(),
        "bottom": (selection.top() + selection.height() - client_rect.top())
        / client_rect.height(),
    }
    return valid_normalized_region(region)


def capture_rect_for_region(client_rect: QRect, region) -> QRect | None:
    """Convert a normalized selection into an absolute client rectangle."""
    normalized = valid_normalized_region(region)
    if normalized is None or client_rect.isEmpty():
        return None
    x = client_rect.x() + round(client_rect.width() * normalized["left"])
    y = client_rect.y() + round(client_rect.height() * normalized["top"])
    width = max(1, round(
        client_rect.width() * (normalized["right"] - normalized["left"])
    ))
    height = max(1, round(
        client_rect.height() * (normalized["bottom"] - normalized["top"])
    ))
    return QRect(x, y, width, height).intersected(client_rect)


def grab_rect(rect: QRect) -> QImage:
    """Grab one screen region, preferring the screen the region sits on."""
    if rect is None or rect.isEmpty():
        return QImage()
    screen = QGuiApplication.screenAt(rect.center()) or QGuiApplication.primaryScreen()
    if screen is None:
        return QImage()
    return screen.grabWindow(
        0, rect.x(), rect.y(), rect.width(), rect.height(),
    ).toImage()


def reward_cards_still_visible(
    image: QImage, bands: list[RowBand], panel_width: int,
) -> bool:
    """Verify the panel still shows the same card structure the scan priced."""
    if image.isNull() or not bands or panel_width <= 0:
        return False
    selected = image.copy(0, 0, min(image.width(), panel_width), image.height())
    _width, current = detect_qimage_reward_cards(selected)
    if len(current) != len(bands):
        return False
    for expected, actual in zip(bands, current):
        overlap = max(
            0, min(expected.bottom, actual.bottom) - max(expected.top, actual.top),
        )
        if overlap / max(1, expected.bottom - expected.top) < 0.6:
            return False
    return True

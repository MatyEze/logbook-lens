import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from expedition_overlay import capture
from expedition_overlay.elevation import (
    ElevatedGameWatch,
    can_be_outranked,
    process_is_elevated,
)

GAME, FOLDER, BROWSER = 30, 10, 20


class _Desktop:
    """Windows and processes with fixed answers, counting every probe.

    One window per process, so the same number stands for both. An exception
    instance is raised instead of returned.
    """

    def __init__(self, elevations):
        self.elevations = dict(elevations)
        self.windows = list(elevations)
        self.owner_failures = set()
        self.probed = []
        self.watch = ElevatedGameWatch(
            self._find, process_id_of=self._owner, is_elevated=self._probe,
        )

    def _find(self):
        if isinstance(self.windows, Exception):
            raise self.windows
        return self.windows

    def _owner(self, hwnd):
        if hwnd in self.owner_failures:
            raise PermissionError("unavailable")
        return hwnd

    def _probe(self, process_id):
        self.probed.append(process_id)
        answer = self.elevations[process_id]
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.mark.parametrize(
    ("elevation", "expected"),
    [
        (True, True),
        (False, False),
        (PermissionError("access denied"), True),
        (OSError("gone"), False),
        (AttributeError("no windll"), False),
    ],
)
def test_only_an_elevated_or_guarded_game_is_noticed(elevation, expected):
    assert _Desktop({GAME: elevation}).watch.poll() is expected


@pytest.mark.parametrize("windows", [[], OSError("listing failed")])
def test_no_window_or_a_failed_listing_is_not_noticed(windows):
    desktop = _Desktop({GAME: True})
    desktop.windows = windows

    assert desktop.watch.poll() is False


@pytest.mark.parametrize(
    ("own", "expected"),
    [
        (False, True),
        (True, False),
        (OSError("gone"), False),
        (PermissionError("denied"), False),
    ],
)
def test_only_a_tool_known_to_be_unelevated_can_be_outranked(own, expected):
    def is_elevated(process_id):
        assert process_id == os.getpid()
        if isinstance(own, Exception):
            raise own
        return own

    assert can_be_outranked(is_elevated=is_elevated) is expected


def test_every_process_is_asked_once_however_long_it_stays_open():
    desktop = _Desktop({FOLDER: False, BROWSER: False, GAME: False})

    assert [desktop.watch.poll() for _ in range(4)] == [False] * 4

    assert sorted(desktop.probed) == [FOLDER, BROWSER, GAME]


@pytest.mark.parametrize("elevation", [True, PermissionError("access denied")])
def test_an_elevated_game_is_noticed_once_and_asked_once(elevation):
    desktop = _Desktop({GAME: elevation})

    assert [desktop.watch.poll() for _ in range(3)] == [True, False, False]
    assert desktop.probed == [GAME]


def test_a_failed_probe_is_repeated_until_it_answers():
    desktop = _Desktop({FOLDER: False, GAME: OSError("try again")})
    assert desktop.watch.poll() is False
    assert desktop.watch.poll() is False

    desktop.elevations[GAME] = True

    assert desktop.watch.poll() is True
    assert desktop.probed.count(GAME) == 3
    assert desktop.probed.count(FOLDER) == 1


def test_an_elevated_relaunch_of_a_normal_game_is_noticed():
    desktop = _Desktop({GAME: False})
    assert desktop.watch.poll() is False

    relaunched = GAME + 1
    desktop.elevations[relaunched] = True
    desktop.windows = [relaunched]

    assert desktop.watch.poll() is True
    assert desktop.probed == [GAME, relaunched]


@pytest.mark.parametrize("before", [False, True])
def test_a_closed_game_is_forgotten_so_a_reused_id_is_judged_afresh(before):
    desktop = _Desktop({GAME: before})
    assert desktop.watch.poll() is before
    desktop.windows = []
    assert desktop.watch.poll() is False

    desktop.elevations[GAME] = True
    desktop.windows = [GAME]

    assert desktop.watch.poll() is True


def test_a_failed_lookup_never_forgets_a_game_that_is_still_open():
    desktop = _Desktop({FOLDER: False, GAME: True})
    assert desktop.watch.poll() is True

    desktop.owner_failures = {GAME}
    assert desktop.watch.poll() is False
    desktop.owner_failures = set()
    assert desktop.watch.poll() is False, "it would be reported twice"

    listed, desktop.windows = desktop.windows, OSError("listing failed")
    assert desktop.watch.poll() is False
    desktop.windows = listed
    assert desktop.watch.poll() is False, "it would be reported twice"
    assert sorted(desktop.probed) == [FOLDER, GAME]


def test_a_window_without_an_owner_does_not_hide_an_elevated_game():
    desktop = _Desktop({FOLDER: False, GAME: True})
    desktop.owner_failures = {FOLDER}

    assert desktop.watch.poll() is True


@pytest.mark.skipif(sys.platform != "win32", reason="uses the Win32 window lookup")
@pytest.mark.parametrize("foreground", [1, 2, 3, 4, 5])
def test_an_elevated_game_is_found_among_its_namesakes_whichever_has_focus(
    monkeypatch, foreground,
):
    titles = {
        1: "Path of Exile 2",  # an Explorer folder
        2: "Path of Exile 2 - Mozilla Firefox",
        3: "Path of Exile 2",  # the game
        4: "Path of Exile Trade - Microsoft Edge",
        5: "Untitled - Notepad",
    }

    def write_title(hwnd, buffer, _size):
        buffer.value = titles[hwnd]
        return len(titles[hwnd])

    user32 = SimpleNamespace(
        GetForegroundWindow=lambda: foreground,
        GetWindowTextLengthW=lambda hwnd: len(titles[hwnd]),
        GetWindowTextW=write_title,
        IsWindowVisible=lambda hwnd: True,
        EnumWindows=lambda callback, _: [callback(hwnd, 0) for hwnd in titles],
    )
    monkeypatch.setattr(capture.ctypes, "windll", SimpleNamespace(user32=user32))

    assert capture.path_of_exile_windows() == [1, 2, 3, 4]
    assert ElevatedGameWatch(
        capture.path_of_exile_windows,
        process_id_of=lambda hwnd: -hwnd,
        is_elevated=lambda process_id: process_id == -3,
    ).poll() is True


@pytest.mark.skipif(sys.platform != "win32", reason="reads a Windows token")
def test_the_real_probe_reads_this_process_and_a_child_alike():
    child = subprocess.Popen(
        [sys.executable, "-c", "input()"], stdin=subprocess.PIPE,
    )
    try:
        own = process_is_elevated(os.getpid())
        assert isinstance(own, bool)
        assert process_is_elevated(child.pid) is own, "a child inherits our token"
    finally:
        child.communicate(b"\n", timeout=10)

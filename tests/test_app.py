"""Checks for the tray shell.

The shell is thin Qt glue around modules that are covered on their own, so
most of it is verified for wiring rather than behaviour: a broken import or a
renamed collaborator must fail here instead of at the user's first hotkey
press. What the player actually sees during a scan is covered for real, with
the window, the screen grabs and the overlay replaced by stand-ins.
"""

import inspect
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEventLoop, QRect, Qt, QTimer
from PySide6.QtGui import QImage

from expedition_overlay import app, capture, ocr
from expedition_overlay.config import (
    DEFAULT_LEAGUE,
    AppConfig,
    league_is_unset,
    load_config,
    save_config,
)
from expedition_overlay.controller import (
    RewardPriceRow,
    ScanController,
    ScanError,
    ScanResult,
)
from expedition_overlay.elevation import ElevatedGameWatch
from expedition_overlay.overlay import (
    STATUS_FAILURE_PREFIX,
    STATUS_KIND_FAILURE,
    STATUS_KIND_SCANNING,
    scanning_status,
)
from expedition_overlay.settings_dialog import SettingsDialog
from expedition_overlay.updater import UpdateCheckError, UpdateCheckResult
from expedition_overlay.version import __version__

CLIENT_RECT = QRect(100, 50, 800, 600)
CAPTURE_RECT = QRect(300, 200, 200, 150)


class _StubUpdater:
    """A development checkout: nothing to download and nothing to restart into."""

    available = False

    def current_version(self) -> str:
        return "0.0.0"

    def check(self):
        return None

    def download(self, result) -> bool:
        return False

    def apply_and_restart(self, result) -> bool:
        return False


class _RecordingOverlay:
    """Stands in for the widget and remembers what it was asked to draw."""

    def __init__(self):
        self.statuses = []
        self.highlights = []
        self.prices = []
        self.hides = 0

    def set_status_highlights(self, rects):
        self.highlights.append(tuple(rects))

    def show_status(self, client_rect, anchor, status):
        self.statuses.append((
            QRect(client_rect), None if anchor is None else QRect(anchor), status,
        ))

    def show_prices(self, client_rect, source_width, source_height, panel_right, rows):
        self.prices.append((QRect(client_rect), tuple(rows), panel_right))

    def hide(self):
        self.hides += 1

    def set_style(self, **_style):
        pass


class _Band:
    def __init__(self, top: int, bottom: int):
        self.top = top
        self.bottom = bottom


class _PreparedFrame:
    """The part of ocr.PreparedOcrFrame the row outlines are measured from."""

    def __init__(self):
        self.width = 400
        self.height = 300
        self.panel_width = 360
        self.bands = (_Band(0, 100), _Band(120, 260))


@pytest.fixture()
def tray_app(qapp, tmp_path, monkeypatch):
    """A real shell whose overlay and tray messages are recorded, not shown."""
    shell = app.ExpeditionOverlayApp(
        config_path=tmp_path / "config.json", updater=_StubUpdater(),
    )
    overlay = _RecordingOverlay()
    shell._overlay = overlay
    notifications: list[str] = []
    monkeypatch.setattr(
        shell, "_notify", lambda message, icon: notifications.append(message),
    )
    monkeypatch.setattr(capture, "path_of_exile_client_rect", lambda: QRect(CLIENT_RECT))
    monkeypatch.setattr(
        capture, "capture_rect_for_region",
        lambda client_rect, region: QRect(CAPTURE_RECT),
    )
    try:
        yield shell, overlay, notifications
    finally:
        shell.close()


def test_the_tray_shell_imports_and_exposes_its_entry_point():
    assert callable(app.run)
    assert app.CAPTURE_FRAME_COUNT == 3
    assert app.PANEL_MONITOR_MISSES_BEFORE_HIDE == 2


def test_the_shell_passes_the_real_retry_builder_into_the_controller():
    source = inspect.getsource(app.ExpeditionOverlayApp.__init__)

    assert "ocr.prepare_retry_row_images" in source
    assert (
        len(inspect.signature(ScanController.__init__).parameters) == 6
    ), "ScanController collaborators changed; update the shell wiring"


def test_the_shell_configures_the_ocr_helper_from_the_stored_settings():
    source = inspect.getsource(app.ExpeditionOverlayApp.__init__)

    assert "self._config.ocr_language" in source
    assert "helper_path=self._config.ocr_helper_path" in source
    assert ocr.DEFAULT_OCR_LANGUAGE == "en-US"


def test_the_main_entry_point_starts_the_tray_application():
    main_source = (app.Path(__file__).resolve().parents[1] / "main.py").read_text(
        encoding="utf-8",
    )

    assert "from expedition_overlay.app import run" in main_source
    assert "SystemExit(run())" in main_source


def test_the_velopack_hook_runs_before_anything_else_in_the_entry_point():
    main_source = (app.Path(__file__).resolve().parents[1] / "main.py").read_text(
        encoding="utf-8",
    )

    assert "velopack.App().run()" in main_source
    assert main_source.index("import velopack") < main_source.index("import sys"), (
        "the Velopack hook must run before the application is even importable"
    )


def test_the_startup_update_path_downloads_and_restarts_without_asking():
    source = inspect.getsource(app.ExpeditionOverlayApp._install_update_now)

    assert "self._updater.check()" in source
    assert "self._updater.download(result)" in source
    assert "self._updater.apply_and_restart(result)" in source


def test_the_update_flow_stays_switched_off_without_a_velopack_install():
    source = inspect.getsource(app.ExpeditionOverlayApp._start_update_flow)

    assert "if not self._updater.available" in source
    assert "threading.Thread(target=self._install_update_now, daemon=True)" in source
    assert "self._update_timer.start()" in source


def test_the_periodic_check_only_offers_the_release_it_already_downloaded():
    poll = inspect.getsource(app.ExpeditionOverlayApp._poll_for_updates)
    prepare = inspect.getsource(app.ExpeditionOverlayApp._prepare_update)

    assert "threading.Thread(target=self._prepare_update, daemon=True)" in poll
    assert "self._updater.download(result)" in prepare
    assert "self._update_found.emit(result)" in prepare
    assert "apply_and_restart" not in prepare, (
        "a running session must never be restarted without the user asking"
    )
    assert app.UPDATE_CHECK_INTERVAL_MS == 2 * 60 * 60 * 1000


def test_a_found_update_reaches_both_the_tray_menu_and_a_balloon():
    source = inspect.getsource(app.ExpeditionOverlayApp._offer_update)

    assert "self._update_action.setVisible(True)" in source
    assert "and restart" in source
    assert "self._notify(" in source


def test_the_tray_menu_carries_a_hidden_update_entry_from_the_start():
    source = inspect.getsource(app.ExpeditionOverlayApp._build_tray)

    assert "self._update_action.setVisible(False)" in source
    assert "self._update_action.triggered.connect(self.apply_pending_update)" in source
    assert "self._tray_tooltip()" in source


def test_the_tray_icon_is_the_logbook_not_the_price_plate_orb():
    source = inspect.getsource(app.ExpeditionOverlayApp._build_tray)

    assert "QIcon(str(logbook_icon_path()))" in source
    assert callable(app.logbook_icon_path)
    assert not hasattr(app, "exalted_icon_path"), (
        "the Exalted Orb belongs to the overlay's price plates only"
    )


def test_the_settings_dialog_is_told_about_the_pending_update():
    source = inspect.getsource(app.ExpeditionOverlayApp.open_settings)

    assert "version=self._updater.current_version()" in source
    assert "self.apply_pending_update if self._updater.available else None" in source
    assert "pending_update_version=" in source
    assert "dialog.settings()" in source


def test_the_tray_tooltip_shows_the_running_version():
    source = inspect.getsource(app.ExpeditionOverlayApp._tray_tooltip)

    assert "self._updater.current_version()" in source
    assert __version__.count(".") == 2, "the version must stay a three-part string"


def test_a_scan_says_so_over_the_reward_region_before_any_price_exists(
    tray_app, monkeypatch,
):
    shell, overlay, _ = tray_app
    monkeypatch.setattr(shell, "_capture_frame", lambda: None)

    assert shell.request_scan() is True

    client_rect, anchor, status = overlay.statuses[-1]
    assert len(overlay.statuses) == 1
    assert status.kind == STATUS_KIND_SCANNING
    assert client_rect == CLIENT_RECT
    assert anchor == QRect(200, 150, 200, 150), (
        "the region must be drawn in the overlay's client coordinates"
    )


def test_a_capture_that_fails_reaches_the_screen_and_the_tray(tray_app, monkeypatch):
    shell, overlay, notifications = tray_app
    monkeypatch.setattr(capture, "grab_rect", lambda rect: QImage())

    shell.request_scan()

    kinds = [status.kind for _, _, status in overlay.statuses]
    assert kinds == [STATUS_KIND_SCANNING, STATUS_KIND_FAILURE]
    assert overlay.statuses[-1][2].text.startswith(STATUS_FAILURE_PREFIX)
    assert "could not be captured" in notifications[-1]
    assert shell._running is False


def test_a_missing_region_is_reported_without_pretending_to_know_where(
    tray_app, monkeypatch,
):
    shell, overlay, notifications = tray_app
    monkeypatch.setattr(capture, "capture_rect_for_region", lambda client, region: None)

    assert shell.request_scan() is False

    _, anchor, status = overlay.statuses[-1]
    assert len(overlay.statuses) == 1
    assert anchor is None, "there is no region to point at yet"
    assert status.kind == STATUS_KIND_FAILURE
    assert "Set region" in status.text
    assert "Set region" in notifications[-1]


def test_prices_replace_whatever_status_was_on_screen(tray_app):
    shell, overlay, _ = tray_app
    result = ScanResult(
        rows=(RewardPriceRow(10, 30, "5.5 ex/each", 5.5),),
        stable_count=1,
        source_width=200,
        source_height=150,
        panel_right=180,
        capture_panel_width=200,
        bands=(),
    )

    shell._show_result((QRect(CLIENT_RECT), result))

    assert overlay.statuses == []
    assert overlay.prices[-1][0] == CLIENT_RECT
    assert overlay.prices[-1][2] == 180, (
        "the panel's right edge is what keeps every plate outside the region"
    )
    assert shell._running is False


def test_startup_and_update_problems_never_cover_the_game(tray_app):
    shell, overlay, notifications = tray_app

    shell._startup_failed.emit("The OCR language pack is missing.")
    shell._update_failed.emit("Version 9.9.9 could not be installed.")

    assert overlay.statuses == []
    assert len(notifications) == 2


def test_the_warm_up_reports_a_startup_problem_not_a_failed_scan():
    source = inspect.getsource(app.ExpeditionOverlayApp._warm_up)

    assert "self._startup_failed.emit" in source
    assert "_scan_failed" not in source, (
        "a missing language pack at startup is not a scan the player asked for"
    )


def test_every_row_the_reader_found_is_outlined_before_the_prices_arrive(
    tray_app, monkeypatch,
):
    shell, overlay, _ = tray_app
    monkeypatch.setattr(shell, "_capture_frame", lambda: None)
    shell.request_scan()
    monkeypatch.setattr(ocr, "prepare_qimage_rows", lambda image: _PreparedFrame())

    def _no_names(*_args, **_kwargs):
        raise ScanError("No reward names were read.")

    monkeypatch.setattr(shell._controller, "scan", _no_names)

    shell._process([object()], QRect(CLIENT_RECT), QRect(CAPTURE_RECT))

    assert overlay.highlights[-1] == (
        QRect(200, 150, 180, 50), QRect(200, 210, 180, 70),
    ), "the outlines must land on the reward rows in client coordinates"


def test_rows_found_after_the_overlay_moved_on_are_never_drawn(tray_app):
    shell, overlay, _ = tray_app
    shell._running = True
    shell._scan_generation = shell._overlay_generation
    shell.hide_overlay()

    shell._rows_detected.emit((QRect(0, 0, 10, 10),))

    assert overlay.highlights == [], "a hidden overlay gets no late outlines"
    shell._running = False
    shell._scan_generation = shell._overlay_generation
    shell._rows_detected.emit((QRect(0, 0, 10, 10),))
    assert overlay.highlights == [], "a finished scan gets none either"


def test_a_stale_failure_timeout_never_hides_a_newer_plate(tray_app):
    shell, overlay, _ = tray_app
    shell._client_rect = QRect(CLIENT_RECT)
    shell._report_scan_failure("The game window could not be captured.")
    stale = shell._overlay_generation
    shell._show_status(QRect(CLIENT_RECT), None, scanning_status())

    shell._hide_status(stale)

    assert overlay.hides == 0
    shell._hide_status(shell._overlay_generation)
    assert overlay.hides == 1
    assert app.FAILURE_PLATE_TIMEOUT_MS >= 3000


# Process ids of the game.
FIRST_LAUNCH, SECOND_LAUNCH, THIRD_LAUNCH = 101, 202, 303


@pytest.fixture()
def elevation(tray_app, monkeypatch):
    """The shell with start() cut off from the outside and the box recorded."""
    shell, _, _ = tray_app
    monkeypatch.setattr(shell._tray, "show", lambda: None)
    monkeypatch.setattr(shell._hotkey, "start", lambda: True)
    monkeypatch.setattr(shell, "_warm_up", lambda: None)
    monkeypatch.setattr(shell, "_check_league", lambda: None)
    monkeypatch.setattr(shell, "_capture_frame", lambda: None)
    state = SimpleNamespace(
        games={FIRST_LAUNCH}, own=False, boxes=[], on_exec=lambda: None,
    )
    # One window per process, so the same number can stand for both.
    shell._elevated_games = ElevatedGameWatch(
        lambda: state.games,
        process_id_of=lambda hwnd: hwnd,
        is_elevated=lambda process_id: True,
    )
    monkeypatch.setattr(app, "can_be_outranked", lambda: not state.own)

    def record(box):
        state.boxes.append(box)
        state.on_exec()

    monkeypatch.setattr(app.QMessageBox, "exec", record)
    return state


def test_a_game_elevated_after_the_start_is_reported_in_a_box(tray_app, elevation):
    shell, _, notifications = tray_app
    elevation.games = set()
    shell.start()
    timer = shell._elevation_timer
    timer.timeout.emit()
    assert elevation.boxes == []
    assert timer.interval() == app.ELEVATION_CHECK_INTERVAL_MS

    elevation.games = {FIRST_LAUNCH}
    timer.timeout.emit()

    assert len(elevation.boxes) == 1
    box = elevation.boxes[0]
    assert app.APP_NAME in box.windowTitle()
    assert "administrator rights" in box.text()
    assert box.windowFlags() & Qt.WindowStaysOnTopHint
    assert notifications == [], "Windows hides balloons while a game runs"


def test_every_launch_of_an_elevated_game_is_reported_once(tray_app, elevation):
    shell, _, _ = tray_app
    shell.start()
    timer = shell._elevation_timer
    shown = []
    for games in (
        {FIRST_LAUNCH}, {FIRST_LAUNCH},  # opened, and still open
        None, {FIRST_LAUNCH},  # one failed listing while it stays open
        set(), set(),  # closed
        {SECOND_LAUNCH}, {SECOND_LAUNCH},  # reopened
        {THIRD_LAUNCH},  # restarted faster than the poll could notice
        set(), {THIRD_LAUNCH},  # reopened under a process id used before
    ):
        elevation.games = games
        timer.timeout.emit()
        shown.append(len(elevation.boxes))

    assert shown == [1, 1, 1, 1, 1, 1, 2, 2, 3, 3, 4]
    assert timer.isActive(), "the next launch has to be noticed too"


def test_the_elevation_box_never_opens_on_top_of_itself(
    tray_app, elevation, monkeypatch,
):
    shell, _, _ = tray_app
    shell.start()

    def poll_behind_the_box():
        monkeypatch.setattr(
            app.QApplication, "activeModalWidget", lambda: elevation.boxes[0],
        )
        elevation.games = {FIRST_LAUNCH, SECOND_LAUNCH}
        shell._elevation_timer.timeout.emit()

    elevation.on_exec = poll_behind_the_box
    shell._elevation_timer.timeout.emit()

    assert len(elevation.boxes) == 1


def test_the_elevation_timer_really_drives_the_check(tray_app, elevation):
    shell, _, _ = tray_app
    loop = QEventLoop()
    elevation.on_exec = loop.quit
    shell._elevation_timer.setInterval(1)
    QTimer.singleShot(5000, loop.quit)

    shell.start()
    loop.exec()

    assert len(elevation.boxes) == 1


def test_an_elevated_tool_never_polls_for_an_elevated_game(tray_app, elevation):
    shell, _, _ = tray_app
    elevation.own = True

    shell.start()

    assert not shell._elevation_timer.isActive()
    assert elevation.boxes == []


def test_the_elevation_box_waits_for_a_running_scan(tray_app, elevation):
    shell, _, _ = tray_app
    shell.start()
    assert shell.request_scan() is True

    shell._elevation_timer.timeout.emit()
    assert elevation.boxes == [], "the box would land in the captured frames"
    assert shell._elevation_timer.isActive()

    shell._running = False
    shell._elevation_timer.timeout.emit()
    assert len(elevation.boxes) == 1


def test_the_elevation_box_waits_for_an_open_dialog(tray_app, elevation, monkeypatch):
    shell, _, _ = tray_app
    shell.start()
    monkeypatch.setattr(app.QApplication, "activeModalWidget", lambda: object())

    shell._elevation_timer.timeout.emit()

    assert elevation.boxes == [], "it could open unreachable under the dialog"
    assert shell._elevation_timer.isActive()


LIVE_LEAGUES = ("Conquerors of Wraeclast", "HC Conquerors of Wraeclast", "Standard")


@pytest.fixture()
def prefetches(tray_app, monkeypatch):
    """Keep the background prefetch away from the network."""
    shell, _, _ = tray_app
    calls = []
    monkeypatch.setattr(
        shell._controller, "prefetch_prices", lambda: calls.append(True),
    )
    return calls


def _store(shell, config):
    """Put the shell in the state of a start with an already stored config."""
    save_config(config, shell._config_path)
    shell._config = config
    shell._league_unset = league_is_unset(shell._config_path)


def test_a_first_run_stores_the_current_challenge_league(
    tray_app, prefetches, monkeypatch,
):
    shell, _, notifications = tray_app
    monkeypatch.setattr(app, "current_economy_leagues", lambda: LIVE_LEAGUES)

    shell._load_leagues()

    assert load_config(shell._config_path).league == "Conquerors of Wraeclast"
    assert not league_is_unset(shell._config_path)
    assert len(notifications) == 1
    assert "Conquerors of Wraeclast" in notifications[0]


def test_an_offline_first_run_uses_the_default_and_resolves_it_later(
    tray_app, prefetches, monkeypatch,
):
    shell, _, notifications = tray_app

    def offline():
        raise OSError("offline")

    monkeypatch.setattr(app, "current_economy_leagues", offline)
    shell._load_leagues()
    assert shell._config.league == DEFAULT_LEAGUE
    assert notifications == []

    region = {"left": 0.1, "top": 0.2, "right": 0.4, "bottom": 0.8}
    monkeypatch.setattr(app, "choose_region", lambda: region)
    shell.set_region()
    assert load_config(shell._config_path).region == region
    assert league_is_unset(shell._config_path), (
        "storing a region must not turn the stand-in league into a choice"
    )

    monkeypatch.setattr(app, "current_economy_leagues", lambda: LIVE_LEAGUES)
    shell._load_leagues()
    assert load_config(shell._config_path).league == "Conquerors of Wraeclast"


def test_an_ended_league_is_reported_once_and_never_switched(tray_app):
    shell, overlay, notifications = tray_app
    config = AppConfig(league="Forbidden Rites")
    _store(shell, config)

    shell._leagues_loaded.emit(LIVE_LEAGUES)
    shell._leagues_loaded.emit(LIVE_LEAGUES)

    assert len(notifications) == 1
    assert "Forbidden Rites" in notifications[0]
    assert "frozen" in notifications[0]
    assert overlay.statuses == [], "it is not a scan the player asked for"
    assert load_config(shell._config_path) == config


@pytest.mark.parametrize(
    ("config", "leagues"),
    [
        (AppConfig(league="Standard"), LIVE_LEAGUES),
        (AppConfig(league="My Friends", league_custom=True), LIVE_LEAGUES),
        (AppConfig(league="Forbidden Rites"), ()),
    ],
)
def test_live_custom_and_unknown_leagues_raise_no_warning(tray_app, config, leagues):
    shell, _, notifications = tray_app
    _store(shell, config)

    shell._leagues_loaded.emit(leagues)

    assert notifications == []
    assert load_config(shell._config_path) == config


def test_saving_other_settings_keeps_a_league_resolved_behind_the_dialog(
    tray_app, prefetches, monkeypatch,
):
    shell, _, _ = tray_app

    class _Dialog:
        Accepted = 1

        def __init__(self, config, **_kwargs):
            self._config = config

        def exec(self):
            shell._leagues_loaded.emit(LIVE_LEAGUES)
            return self.Accepted

        def settings(self):
            return app.replace(self._config, hotkey="alt+q")

        def show_update_check(self, version, error):
            pass

    monkeypatch.setattr(app, "SettingsDialog", _Dialog)
    monkeypatch.setattr(shell._hotkey, "configure", lambda hotkey: None)
    monkeypatch.setattr(shell._hotkey, "start", lambda: True)

    shell.open_settings()

    stored = load_config(shell._config_path)
    assert (stored.league, stored.hotkey) == ("Conquerors of Wraeclast", "alt+q")


class _InstalledUpdater(_StubUpdater):
    """An installed copy whose check answers only when the test lets it."""

    available = True

    def __init__(self, result=None, *, downloads=True, error=None):
        self.checks = 0
        self.restarts = 0
        self._result = result
        self._downloads = downloads
        self._error = error
        self._started = threading.Event()
        self._release = threading.Event()
        self._thread = None

    def check(self):
        self.checks += 1
        self._thread = threading.current_thread()
        self._started.set()
        assert self._release.wait(timeout=5)
        if self._error is not None:
            raise self._error
        return self._result

    def download(self, result) -> bool:
        return self._downloads

    def apply_and_restart(self, result) -> bool:
        self.restarts += 1
        return True

    def finish(self):
        assert self._started.wait(timeout=5)
        self._release.set()
        self._thread.join(timeout=5)
        assert not self._thread.is_alive()
        QCoreApplication.processEvents()


def _open_settings(shell, monkeypatch, while_open):
    """Open the real dialog and run ``while_open(dialog)`` instead of its loop."""
    opened = []

    def run(dialog):
        opened.append(dialog)
        while_open(dialog)
        return SettingsDialog.Rejected

    monkeypatch.setattr(app, "current_economy_leagues", lambda: ())
    monkeypatch.setattr(SettingsDialog, "exec", run)
    shell.open_settings()
    return opened[0]


@pytest.mark.parametrize(
    ("updater", "label", "installable"),
    [
        (_InstalledUpdater(UpdateCheckResult("1.4.0")), "1.4.0 is downloaded", True),
        (_InstalledUpdater(), "is up to date", False),
        (
            _InstalledUpdater(error=UpdateCheckError("http status: 403")),
            "Could not check for updates: http status: 403", False,
        ),
        (
            _InstalledUpdater(UpdateCheckResult("1.4.0"), downloads=False),
            "1.4.0 could not be downloaded", False,
        ),
    ],
    ids=["found", "up-to-date", "check-failed", "download-failed"],
)
def test_a_manual_check_reports_its_outcome_without_restarting(
    tray_app, monkeypatch, updater, label, installable,
):
    shell, _, notifications = tray_app
    shell._updater = updater

    def check(dialog):
        dialog.check_button.click()
        assert "Checking" in dialog.update_label.text()
        updater.finish()
        assert label in dialog.update_label.text()
        assert dialog.update_button.isEnabled() is installable

    _open_settings(shell, monkeypatch, check)

    assert updater.restarts == 0, "only the user picks the moment to restart"
    assert shell._update_action.isVisible() is installable
    assert len(notifications) == int(installable)


def test_a_manual_check_joins_the_poll_already_in_flight(tray_app, monkeypatch):
    shell, _, _ = tray_app
    updater = shell._updater = _InstalledUpdater()
    shell._poll_for_updates()

    def check(dialog):
        dialog.check_button.click()
        updater.finish()
        assert "is up to date" in dialog.update_label.text()

    _open_settings(shell, monkeypatch, check)
    assert updater.checks == 1

    shell._poll_for_updates()
    updater.finish()
    assert updater.checks == 2, "a finished check must not block the next one"


def test_a_check_ending_after_the_dialog_closed_still_reaches_the_tray(
    tray_app, monkeypatch,
):
    shell, _, notifications = tray_app
    updater = shell._updater = _InstalledUpdater(UpdateCheckResult("1.4.0"))

    dialog = _open_settings(
        shell, monkeypatch, lambda dialog: dialog.check_button.click(),
    )
    updater.finish()

    assert "Checking" in dialog.update_label.text(), "a closed dialog hears nothing"
    assert shell._update_action.isVisible()
    assert "1.4.0" in notifications[-1]


def test_a_development_build_offers_no_update_check(tray_app, monkeypatch):
    shell, _, _ = tray_app

    def look(dialog):
        assert dialog.check_button is None

    _open_settings(shell, monkeypatch, look)


@pytest.mark.parametrize("start", ["_start_update_flow", "_poll_for_updates"])
def test_a_failed_background_check_stays_silent_and_allows_the_next(tray_app, start):
    shell, overlay, notifications = tray_app
    updater = shell._updater = _InstalledUpdater(error=UpdateCheckError("offline"))

    getattr(shell, start)()
    updater.finish()

    assert notifications == []
    assert overlay.statuses == []
    shell._poll_for_updates()
    updater.finish()
    assert updater.checks == 2

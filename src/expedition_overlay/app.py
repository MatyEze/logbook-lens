"""Tray application that wires the hotkey, the scan pipeline and the overlay."""

from __future__ import annotations

import sys
import threading
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QMenu,
    QMessageBox,
    QStyle,
    QSystemTrayIcon,
)

from . import capture, ocr
from .config import AppConfig, league_is_unset, load_config, save_config
from .controller import ROW_STATUS_PRICED, ScanController, ScanError, ScanResult
from .elevation import ElevatedGameWatch, can_be_outranked
from .hotkeys import GlobalHotkey
from .matching import SafeRewardNameResolver, load_reward_name_bundle
from .overlay import (
    PriceOverlay,
    detected_row_rects,
    failure_status,
    logbook_icon_path,
    scanning_status,
)
from .pricing import (
    ExpeditionPriceService,
    current_economy_leagues,
    league_has_ended,
)
from .region_dialog import choose_region
from .settings_dialog import SettingsDialog
from .updater import AppUpdater, UpdateCheckError, UpdateCheckResult
from .version import APP_NAME

CAPTURE_FRAME_COUNT = 3
CAPTURE_FRAME_INTERVAL_MS = 220
PANEL_MONITOR_INTERVAL_MS = 650
PANEL_MONITOR_MISSES_BEFORE_HIDE = 2
TRAY_MESSAGE_TIMEOUT_MS = 6000
# Long enough to read the reason without leaving the game covered.
FAILURE_PLATE_TIMEOUT_MS = 5000
# Two hours: often enough to pick a release up the same session, rare enough
# that a played evening spends almost no time talking to GitHub.
UPDATE_CHECK_INTERVAL_MS = 2 * 60 * 60 * 1000
# A league can end while the tool sits in the tray for days.
LEAGUE_CHECK_INTERVAL_MS = 2 * 60 * 60 * 1000
# Soon enough to explain a dead hotkey before the player gives up on it; most
# checks only list the open windows.
ELEVATION_CHECK_INTERVAL_MS = 3000


class ExpeditionOverlayApp(QObject):
    """Owns the scan lifecycle and keeps every Qt call on the main thread."""

    _scan_requested = Signal()
    _scan_finished = Signal(object)
    _rows_detected = Signal(object)
    _scan_failed = Signal(str)
    # Startup and update problems are not a scan the player just asked for, so
    # they stay in the tray instead of covering the game with a red plate.
    _startup_failed = Signal(str)
    _leagues_loaded = Signal(object)
    _update_found = Signal(object)
    _update_failed = Signal(str)
    # Ends every check: the version made ready, or None and why it is missing.
    _update_checked = Signal(object, str)

    def __init__(self, config_path: Path | None = None, parent=None, *, updater=None):
        super().__init__(parent)
        self._config_path = config_path
        self._config = load_config(config_path)
        # True until poe.ninja or the user names a league; the default merely
        # stands in for it, and is never stored as if it had been chosen.
        self._league_unset = league_is_unset(config_path)
        self._reported_ended_leagues: set[str] = set()
        self._elevated_games = ElevatedGameWatch(capture.path_of_exile_windows)
        self._prices = ExpeditionPriceService()
        names, dictionary_version = load_reward_name_bundle()
        self._resolver = SafeRewardNameResolver(names, dictionary_version)
        self._ocr = ocr.WindowsOcrServer(
            self._config.ocr_language, helper_path=self._config.ocr_helper_path,
        )
        self._controller = ScanController(
            self._ocr,
            self._resolver,
            self._prices,
            lambda: self._config.league,
            ocr.prepare_retry_row_images,
        )
        self._overlay = PriceOverlay(
            opacity=self._config.overlay.opacity,
            font_size=self._config.overlay.font_size,
        )

        self._running = False
        self._captures: list = []
        self._client_rect: QRect | None = None
        self._capture_rect: QRect | None = None
        self._bands: tuple = ()
        self._capture_panel_width = 0
        self._monitor_misses = 0
        # Bumped by every overlay change, so a pending failure-plate timeout
        # can tell whether it is still hiding its own plate.
        self._overlay_generation = 0
        # The generation the running scan drew its plate in; anything the
        # worker thread reports later belongs to that plate or to nothing.
        self._scan_generation = -1

        self._monitor = QTimer(self)
        self._monitor.setInterval(PANEL_MONITOR_INTERVAL_MS)
        self._monitor.timeout.connect(self._check_panel)

        self._updater = updater if updater is not None else AppUpdater()
        self._pending_update: UpdateCheckResult | None = None
        # Only touched on the UI thread, where every check starts and ends.
        self._update_checking = False
        self._update_timer = QTimer(self)
        self._update_timer.setInterval(UPDATE_CHECK_INTERVAL_MS)
        self._update_timer.timeout.connect(self._poll_for_updates)

        self._league_timer = QTimer(self)
        self._league_timer.setInterval(LEAGUE_CHECK_INTERVAL_MS)
        self._league_timer.timeout.connect(self._check_league)

        self._elevation_timer = QTimer(self)
        self._elevation_timer.setInterval(ELEVATION_CHECK_INTERVAL_MS)
        self._elevation_timer.timeout.connect(self._check_game_elevation)

        self._scan_requested.connect(self.request_scan)
        self._scan_finished.connect(self._show_result)
        self._rows_detected.connect(self._show_detected_rows)
        self._scan_failed.connect(self._report_scan_failure)
        self._startup_failed.connect(self._report_failure)
        self._leagues_loaded.connect(self._review_league)
        self._update_found.connect(self._offer_update)
        self._update_failed.connect(self._report_failure)
        self._update_checked.connect(self._finish_update_check)

        self._tray = self._build_tray()
        self._hotkey = GlobalHotkey(
            self._config.hotkey, self._scan_requested.emit,
        )

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        """Show the tray icon, arm the hotkey and warm the caches."""
        self._tray.show()
        if not self._hotkey.start():
            self._notify(
                f"Could not register the hotkey {self._config.hotkey}. "
                "Change it under Settings.",
                QSystemTrayIcon.Warning,
            )
        threading.Thread(target=self._warm_up, daemon=True).start()
        self._check_league()
        self._league_timer.start()
        self._start_update_flow()
        # The game is usually opened after the tool, so this keeps looking. An
        # elevated tool outranks nothing and has no reason to.
        if can_be_outranked():
            self._elevation_timer.start()

    def close(self) -> None:
        self._update_timer.stop()
        self._league_timer.stop()
        self._elevation_timer.stop()
        self._hotkey.stop()
        self.hide_overlay()
        self._ocr.close()

    def hide_overlay(self) -> None:
        self._overlay_generation += 1
        self._overlay.hide()
        self._monitor.stop()

    def _warm_up(self) -> None:
        """Check the OCR language pack and prefetch prices off the UI thread."""
        try:
            available = ocr.ocr_language_available(
                self._config.ocr_language, helper_path=self._config.ocr_helper_path,
            )
        except RuntimeError as error:
            self._startup_failed.emit(str(error))
            return
        if not available:
            self._startup_failed.emit(str(ocr.missing_language_error(
                self._config.ocr_language,
            )))
            return
        # On a first run the prefetch follows once the league is known.
        if not self._league_unset:
            self._controller.prefetch_prices()

    def _check_game_elevation(self) -> None:
        """Say once per game launch why the hotkey is dead over an elevated game.

        Polled, because the hotkey can never trigger this check itself: its
        key presses are exactly what Windows withholds. A box over a running
        scan would end up in the captured frames, and one under an open dialog
        could not be reached, so both cases wait for a later poll. The warning
        box is such a dialog itself, which keeps a second one from opening.
        """
        if self._running or QApplication.activeModalWidget() is not None:
            return
        if self._elevated_games.poll():
            self._show_elevation_warning()

    def _show_elevation_warning(self) -> None:
        """Use a box, since Windows hides tray balloons while a game runs."""
        box = QMessageBox(
            QMessageBox.Warning,
            f"{APP_NAME} - hotkey blocked",
            "Path of Exile is running with administrator rights, so Windows "
            "keeps the scan hotkey from working in the game.\n\n"
            f"Restart {APP_NAME} with administrator rights to use the hotkey.",
            QMessageBox.Ok,
        )
        # The title bar would otherwise carry the generic window icon.
        box.setWindowIcon(box.style().standardIcon(QStyle.SP_MessageBoxWarning))
        # Without it the box can open unseen behind the game.
        box.setWindowFlag(Qt.WindowStaysOnTopHint)
        box.exec()

    # -- league ------------------------------------------------------------

    def _check_league(self) -> None:
        """Ask poe.ninja for the live leagues off the UI thread."""
        threading.Thread(target=self._load_leagues, daemon=True).start()

    def _load_leagues(self) -> None:
        try:
            leagues = current_economy_leagues()
        except Exception:  # noqa: BLE001 - unknown leagues are never "ended"
            return
        self._leagues_loaded.emit(leagues)

    def _review_league(self, leagues: tuple[str, ...]) -> None:
        """Fill in a league nobody chose, or say that the chosen one is over.

        A stored league is never switched automatically: softcore, hardcore
        and Standard cannot be inferred from an ended league, and a wrong
        guess would show wrong prices without anyone noticing.
        """
        if not leagues:
            return
        if self._league_unset:
            self._league_unset = False
            # poe.ninja lists the current challenge league first.
            self._apply_config(
                replace(self._config, league=leagues[0], league_custom=False),
            )
            self._notify(
                f"League set to {leagues[0]}. Change it under Settings.",
                QSystemTrayIcon.Information,
            )
            threading.Thread(
                target=self._controller.prefetch_prices, daemon=True,
            ).start()
            return
        league = self._config.league
        if league in self._reported_ended_leagues or not league_has_ended(
            league, leagues, custom=self._config.league_custom,
        ):
            return
        self._reported_ended_leagues.add(league)
        self._notify(
            f"League \"{league}\" is no longer tracked by poe.ninja, so its "
            "prices are frozen. Choose a league under Settings.",
            QSystemTrayIcon.Warning,
        )

    # -- updates -----------------------------------------------------------

    def _start_update_flow(self) -> None:
        """Take a waiting release immediately, then keep watching for new ones.

        A development checkout has no Velopack install to update, so the whole
        flow, timer included, stays switched off there.
        """
        if not self._updater.available:
            return
        self._update_checking = True
        threading.Thread(target=self._install_update_now, daemon=True).start()
        self._update_timer.start()

    def _install_update_now(self) -> None:
        """Startup path: update before the user has started working.

        Restarting is free at this point, so no question is asked. Any failure
        is silent; the periodic check will offer the release later instead.
        """
        try:
            result = self._updater.check()
        except UpdateCheckError as error:
            self._update_checked.emit(None, _check_error(error))
            return
        if result is None or not self._updater.download(result):
            self._update_checked.emit(None, _download_error(result))
            return
        if not self._updater.apply_and_restart(result):
            self._update_found.emit(result)
        self._update_checked.emit(result.version, "")

    def _poll_for_updates(self) -> None:
        """Periodic and on-demand path: prepare the release, never restart.

        A check already in flight answers for this one too.
        """
        if self._update_checking:
            return
        self._update_checking = True
        threading.Thread(target=self._prepare_update, daemon=True).start()

    def _prepare_update(self) -> None:
        try:
            result = self._updater.check()
        except UpdateCheckError as error:
            self._update_checked.emit(None, _check_error(error))
            return
        if result is None or not self._updater.download(result):
            self._update_checked.emit(None, _download_error(result))
            return
        self._update_found.emit(result)
        self._update_checked.emit(result.version, "")

    def _finish_update_check(self, _version, _error: str) -> None:
        self._update_checking = False

    def _offer_update(self, result) -> None:
        """Expose a downloaded release; the user picks the moment to restart.

        The tray menu entry is the reliable channel: Windows hides balloon
        notifications while a fullscreen game holds focus, so the balloon is
        only a bonus for anyone looking at the desktop.
        """
        if not isinstance(result, UpdateCheckResult):
            return
        pending = self._pending_update
        if pending is not None and pending.version == result.version:
            return
        self._pending_update = result
        self._update_action.setText(f"Update to v{result.version} and restart")
        self._update_action.setVisible(True)
        self._notify(
            f"Version {result.version} is downloaded. Use the tray menu entry "
            "\"Update and restart\" whenever it suits you.",
            QSystemTrayIcon.Information,
        )

    def apply_pending_update(self) -> None:
        """Restart into the downloaded release, if one is waiting."""
        result = self._pending_update
        if result is None:
            return
        threading.Thread(
            target=self._apply_update, args=(result,), daemon=True,
        ).start()

    def _apply_update(self, result: UpdateCheckResult) -> None:
        if not self._updater.apply_and_restart(result):
            self._update_failed.emit(
                f"Version {result.version} could not be installed. Download it "
                "from the releases page instead."
            )

    # -- scanning ----------------------------------------------------------

    def request_scan(self) -> bool:
        """Start a scan unless one is already in flight."""
        if self._running:
            return False
        client_rect = capture.path_of_exile_client_rect()
        if client_rect is None:
            self._report_failure("The Path of Exile window was not found.")
            return False
        capture_rect = capture.capture_rect_for_region(client_rect, self._config.region)
        if capture_rect is None or capture_rect.isEmpty():
            self._client_rect = QRect(client_rect)
            self._capture_rect = None
            self._report_scan_failure(
                "The reward region is not set. Use the tray menu: Set region."
            )
            return False

        self.hide_overlay()
        self._running = True
        self._client_rect = QRect(client_rect)
        self._capture_rect = QRect(capture_rect)
        self._captures = []
        # Reading the window takes about a second, so the plate says the
        # hotkey arrived before any price can.
        self._show_status(client_rect, self._status_anchor(), scanning_status())
        self._scan_generation = self._overlay_generation
        self._capture_frame()
        return True

    def _status_anchor(self) -> QRect | None:
        """The reward region in the overlay's own coordinates, if it is known."""
        client_rect = self._client_rect
        capture_rect = self._capture_rect
        if client_rect is None or capture_rect is None:
            return None
        return capture_rect.translated(-client_rect.topLeft())

    def _show_status(self, client_rect: QRect, anchor: QRect | None, status) -> None:
        self._overlay_generation += 1
        self._overlay.show_status(client_rect, anchor, status)

    def _hide_status(self, generation: int) -> None:
        """Retire a failure plate unless something newer has replaced it."""
        if generation != self._overlay_generation:
            return
        self.hide_overlay()

    def _capture_frame(self) -> None:
        image = capture.grab_rect(self._capture_rect)
        if image.isNull():
            self._report_scan_failure("The game window could not be captured.")
            return
        self._captures.append(image)
        if len(self._captures) < CAPTURE_FRAME_COUNT:
            QTimer.singleShot(CAPTURE_FRAME_INTERVAL_MS, self._capture_frame)
            return
        images = list(self._captures)
        client_rect = QRect(self._client_rect)
        capture_rect = QRect(self._capture_rect)
        threading.Thread(
            target=self._process,
            args=(images, client_rect, capture_rect),
            daemon=True,
        ).start()

    def _process(self, images, client_rect: QRect, capture_rect: QRect) -> None:
        """Run preprocessing, OCR and pricing away from the UI thread."""
        try:
            prepared = [ocr.prepare_qimage_rows(image) for image in images]
            # The rows are known long before their prices are, and showing
            # them early is what tells the player a missing price was read
            # and not simply overlooked.
            self._rows_detected.emit(detected_row_rects(
                prepared[0].bands,
                prepared[0].width,
                prepared[0].height,
                prepared[0].panel_width,
                capture_rect,
                client_rect,
            ))
            result = self._controller.scan(
                prepared,
                vertical_offset=capture_rect.y() - client_rect.y(),
                vertical_scale=capture_rect.height() / max(1, prepared[0].height),
                panel_right=capture_rect.right() - client_rect.x() + 1,
            )
        except ScanError as error:
            self._scan_failed.emit(str(error))
            return
        except Exception as error:  # noqa: BLE001 - worker boundary reports to the UI
            self._scan_failed.emit(str(error) or type(error).__name__)
            return
        self._scan_finished.emit((client_rect, result))

    def _show_detected_rows(self, rects) -> None:
        """Outline the rows the reader found, while the prices are still coming.

        The worker thread reports them, so a scan that was hidden, replaced or
        already finished in the meantime must draw nothing: only the plate this
        very scan put on screen may grow outlines.
        """
        if not self._running or self._overlay_generation != self._scan_generation:
            return
        self._overlay.set_status_highlights(rects)

    def _show_result(self, payload) -> None:
        client_rect, result = payload
        self._running = False
        if not isinstance(result, ScanResult):
            return
        self._client_rect = QRect(client_rect)
        self._bands = result.bands
        self._capture_panel_width = result.capture_panel_width
        # Rows and panel_right are already in client coordinates, so the
        # overlay's source space must be the client rect, not the capture frame.
        self._overlay_generation += 1
        try:
            self._overlay.show_prices(
                client_rect,
                client_rect.width(),
                client_rect.height(),
                result.panel_right,
                list(result.rows),
            )
        except Exception as error:  # noqa: BLE001 - final UI boundary is reported
            # The overlay itself is what failed, so nothing is drawn on it;
            # the tray is the only channel left.
            self.hide_overlay()
            self._report_failure(f"The prices could not be displayed: {error}")
            return
        self._monitor_misses = 0
        self._monitor.start()
        priced = sum(row.status == ROW_STATUS_PRICED for row in result.rows)
        self._tray.setToolTip(
            f"{self._tray_tooltip()} - showing "
            f"{priced}/{result.stable_count} rewards"
        )

    def _report_failure(self, message: str) -> None:
        self._running = False
        self._notify(message, QSystemTrayIcon.Warning)

    def _report_scan_failure(self, message: str) -> None:
        """Say why the scan the player just asked for produced nothing.

        Windows swallows tray balloons while the game holds the screen full,
        so the plate over the reward region is the channel that arrives; the
        balloon stays for anyone sitting on the desktop.
        """
        self._report_failure(message)
        client_rect = self._client_rect
        if client_rect is None:
            return
        self._show_status(client_rect, self._status_anchor(), failure_status(message))
        generation = self._overlay_generation
        QTimer.singleShot(
            FAILURE_PLATE_TIMEOUT_MS, lambda: self._hide_status(generation),
        )

    def _check_panel(self) -> None:
        """Hide the overlay once the reward panel is gone for two checks."""
        image = capture.grab_rect(self._capture_rect)
        if capture.reward_cards_still_visible(
            image, list(self._bands), self._capture_panel_width,
        ):
            self._monitor_misses = 0
            return
        self._monitor_misses += 1
        if self._monitor_misses >= PANEL_MONITOR_MISSES_BEFORE_HIDE:
            self.hide_overlay()

    # -- tray and settings -------------------------------------------------

    def _tray_tooltip(self) -> str:
        return f"{APP_NAME} v{self._updater.current_version()}"

    def _build_tray(self) -> QSystemTrayIcon:
        tray = QSystemTrayIcon(QIcon(str(logbook_icon_path())), self)
        tray.setToolTip(self._tray_tooltip())
        menu = QMenu()
        for label, handler in (
            ("Scan now", self.request_scan),
            ("Set region", self.set_region),
            ("Settings...", self.open_settings),
        ):
            action = QAction(label, menu)
            action.triggered.connect(handler)
            menu.addAction(action)
        # The menu is built once, so the update entry is created up front and
        # only revealed when a release has finished downloading.
        self._update_action = QAction("Update and restart", menu)
        self._update_action.setVisible(False)
        self._update_action.triggered.connect(self.apply_pending_update)
        menu.addAction(self._update_action)
        menu.addSeparator()
        quit_action = QAction("Quit", menu)
        quit_action.triggered.connect(QApplication.quit)
        menu.addAction(quit_action)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        # The menu is owned by the tray icon, which outlives this call.
        self._tray_menu = menu
        return tray

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.DoubleClick:
            self.request_scan()

    def set_region(self) -> None:
        region = choose_region()
        if region is None:
            return
        self._apply_config(replace(self._config, region=region))
        self._notify("Reward region saved.", QSystemTrayIcon.Information)

    def open_settings(self) -> None:
        opened = self._config
        dialog = SettingsDialog(
            opened,
            load_leagues=current_economy_leagues,
            on_set_region=lambda parent: choose_region(parent),
            version=self._updater.current_version(),
            # A development build has nothing to update, so the dialog is told
            # by the absent callback rather than by a separate flag.
            on_update=self.apply_pending_update if self._updater.available else None,
            on_check_update=(
                self._poll_for_updates if self._updater.available else None
            ),
            pending_update_version=(
                self._pending_update.version if self._pending_update else None
            ),
        )
        self._update_checked.connect(dialog.show_update_check)
        accepted = dialog.exec() == SettingsDialog.Accepted
        self._update_checked.disconnect(dialog.show_update_check)
        if not accepted:
            return
        settings = dialog.settings()
        if _league_choice(settings) == _league_choice(opened):
            # The first-run league may have been resolved behind the dialog.
            settings = replace(
                settings,
                league=self._config.league,
                league_custom=self._config.league_custom,
            )
        self._apply_config(settings)

    def _apply_config(self, config: AppConfig) -> None:
        """Persist the new settings and re-arm whatever they changed."""
        previous = self._config
        self._config = config
        if _league_choice(config) != _league_choice(previous):
            self._league_unset = False
        try:
            save_config(config, self._config_path, omit_league=self._league_unset)
        except OSError as error:
            self._notify(f"Settings could not be saved: {error}", QSystemTrayIcon.Warning)
        self._overlay.set_style(
            opacity=config.overlay.opacity, font_size=config.overlay.font_size,
        )
        if config.hotkey != previous.hotkey:
            self._hotkey.configure(config.hotkey)
            self._hotkey.start()
        if (
            config.ocr_language != previous.ocr_language
            or config.ocr_helper_path != previous.ocr_helper_path
        ):
            self._ocr.close()
            self._ocr.language = config.ocr_language
            self._ocr.helper_path = config.ocr_helper_path

    def _notify(self, message: str, icon) -> None:
        if self._tray.supportsMessages():
            self._tray.showMessage(APP_NAME, message, icon, TRAY_MESSAGE_TIMEOUT_MS)
        else:
            QMessageBox.warning(None, APP_NAME, message)


def _check_error(error: UpdateCheckError) -> str:
    return f"Could not check for updates: {error}"


def _download_error(result: UpdateCheckResult | None) -> str:
    """Describe a found release that could not be fetched; no release, no error."""
    if result is None:
        return ""
    return f"Version {result.version} could not be downloaded. Try again later."


def _league_choice(config: AppConfig) -> tuple[str, bool]:
    return config.league, config.league_custom


def run(argv: list[str] | None = None) -> int:
    """Start the tray application and return its exit code."""
    application = QApplication(argv if argv is not None else sys.argv)
    application.setApplicationName(APP_NAME)
    application.setQuitOnLastWindowClosed(False)
    if not QSystemTrayIcon.isSystemTrayAvailable():
        QMessageBox.critical(
            None, APP_NAME, "This system has no tray area, so the tool cannot run.",
        )
        return 1
    overlay_app = ExpeditionOverlayApp()
    application.aboutToQuit.connect(overlay_app.close)
    overlay_app.start()
    return application.exec()

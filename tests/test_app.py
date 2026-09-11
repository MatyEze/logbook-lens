"""Import-level checks for the tray shell.

The shell is thin Qt glue around modules that are covered on their own, so it
is verified for wiring rather than behaviour: a broken import or a renamed
collaborator must fail here instead of at the user's first hotkey press.
"""

import inspect

from expedition_overlay import app, ocr
from expedition_overlay.controller import ScanController
from expedition_overlay.version import __version__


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

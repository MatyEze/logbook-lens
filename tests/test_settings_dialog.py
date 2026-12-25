"""League selection and update affordances in the settings window."""

import threading

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject

from expedition_overlay.config import AppConfig
from expedition_overlay.settings_dialog import CUSTOM_LEAGUE_LABEL, SettingsDialog


class LeagueLoader:
    """A loader that answers only when the test lets it."""

    def __init__(self, leagues=(), error=None):
        self._leagues = leagues
        self._error = error
        self._started = threading.Event()
        self._release = threading.Event()
        self._thread = None

    def __call__(self):
        self._thread = threading.current_thread()
        self._started.set()
        assert self._release.wait(timeout=5)
        if self._error is not None:
            raise self._error
        return self._leagues

    def finish(self):
        """Answer, then deliver the result to the UI thread."""
        assert self._started.wait(timeout=5)
        self._release.set()
        self._thread.join(timeout=5)
        assert not self._thread.is_alive()
        QCoreApplication.processEvents()


def _listed_leagues(dialog):
    combo = dialog.league_combo
    return [combo.itemText(index) for index in range(combo.count())]


def _choose(dialog, label):
    dialog.league_combo.setCurrentIndex(dialog.league_combo.findText(label))


def test_the_fetched_leagues_are_listed_with_the_configured_one_selected(qapp):
    config = AppConfig(league="Standard")
    loader = LeagueLoader(("Conquerors of Wraeclast", "Standard", "Hardcore"))
    dialog = SettingsDialog(config, load_leagues=loader)

    assert _listed_leagues(dialog) == ["Standard", CUSTOM_LEAGUE_LABEL], (
        "the dialog must be usable before poe.ninja answers"
    )
    loader.finish()

    assert _listed_leagues(dialog) == [
        "Conquerors of Wraeclast", "Standard", "Hardcore", CUSTOM_LEAGUE_LABEL,
    ]
    assert dialog.league_combo.currentText() == "Standard"
    assert dialog.league_hint.isHidden()
    assert dialog.settings() == config
    _choose(dialog, "Hardcore")
    assert dialog.settings().league == "Hardcore"


def test_the_custom_entry_reveals_a_field_and_saves_what_is_typed(qapp):
    dialog = SettingsDialog(AppConfig(league="Standard"))
    assert dialog.custom_league_edit.isHidden()

    _choose(dialog, CUSTOM_LEAGUE_LABEL)
    assert not dialog.custom_league_edit.isHidden()
    dialog.custom_league_edit.setText("  My Friends (PL12345) ")

    settings = dialog.settings()
    assert (settings.league, settings.league_custom) == ("My Friends (PL12345)", True)

    _choose(dialog, "Standard")
    assert dialog.custom_league_edit.isHidden()
    assert dialog.settings() == AppConfig(league="Standard")


def test_an_empty_custom_league_falls_back_to_the_configured_one(qapp):
    config = AppConfig(league="Standard")
    dialog = SettingsDialog(config)
    _choose(dialog, CUSTOM_LEAGUE_LABEL)
    dialog.custom_league_edit.setText("  ")

    assert dialog.settings() == config


def test_a_custom_league_reopens_on_the_custom_entry(qapp):
    config = AppConfig(league="My Friends", league_custom=True)
    loader = LeagueLoader(("Standard", "Hardcore"))
    dialog = SettingsDialog(config, load_leagues=loader)
    loader.finish()

    assert _listed_leagues(dialog) == ["Standard", "Hardcore", CUSTOM_LEAGUE_LABEL]
    assert dialog.league_combo.currentText() == CUSTOM_LEAGUE_LABEL
    assert not dialog.custom_league_edit.isHidden()
    assert dialog.custom_league_edit.text() == "My Friends"
    assert dialog.league_hint.isHidden(), "a custom league is never called ended"
    assert dialog.settings() == config


def test_opening_with_a_custom_league_flashes_no_stray_window(qapp):
    shown = []

    class _ShowSpy(QObject):
        def eventFilter(self, watched, event):
            if event.type() == QEvent.Show and watched.isWidgetType():
                shown.append(type(watched).__name__)
            return False

    spy = _ShowSpy()
    qapp.installEventFilter(spy)
    try:
        SettingsDialog(AppConfig(league="My Friends", league_custom=True))
    finally:
        qapp.removeEventFilter(spy)

    assert shown == [], "a field without a parent opens as its own window"


def test_an_ended_league_is_marked_but_saved_under_its_own_name(qapp):
    config = AppConfig(league="Forbidden Rites")
    loader = LeagueLoader(("Conquerors of Wraeclast", "Standard"))
    dialog = SettingsDialog(config, load_leagues=loader)
    loader.finish()

    assert dialog.league_combo.currentText() == "Forbidden Rites (ended)"
    assert not dialog.league_hint.isHidden()
    assert dialog.settings() == config

    _choose(dialog, "Standard")
    assert dialog.league_hint.isHidden()


def test_a_failed_league_request_marks_nothing_and_leaves_the_dialog_usable(qapp):
    config = AppConfig(league="Forbidden Rites")
    loader = LeagueLoader(error=OSError("offline"))
    dialog = SettingsDialog(config, load_leagues=loader)
    loader.finish()

    assert _listed_leagues(dialog) == ["Forbidden Rites", CUSTOM_LEAGUE_LABEL]
    assert dialog.league_hint.isHidden()
    assert dialog.settings() == config


def test_leagues_arriving_late_do_not_disturb_a_custom_league(qapp):
    loader = LeagueLoader(("Standard", "Hardcore"))
    dialog = SettingsDialog(AppConfig(league="Standard"), load_leagues=loader)
    _choose(dialog, CUSTOM_LEAGUE_LABEL)
    dialog.custom_league_edit.setText("My Friends")
    loader.finish()

    assert dialog.settings().league == "My Friends"
    assert not dialog.custom_league_edit.isHidden()


def test_leagues_arriving_after_the_dialog_is_gone_are_dropped(qapp):
    loader = LeagueLoader(("Standard",))
    dialog = SettingsDialog(AppConfig(), load_leagues=loader)
    shiboken6.delete(dialog)

    loader.finish()


def test_a_development_build_says_so_and_offers_no_update_button(qapp):
    dialog = SettingsDialog(AppConfig(), version="0.1.0")

    assert dialog.version_label.text() == "0.1.0"
    assert dialog.update_button is None
    assert dialog.check_button is None
    assert "development build" in dialog.update_label.text()


def test_the_update_button_is_disabled_while_nothing_is_pending(qapp):
    dialog = SettingsDialog(AppConfig(), on_update=lambda: None)

    assert dialog.update_button is not None
    assert dialog.update_button.isEnabled() is False
    assert "No update is pending" in dialog.update_label.text()


def test_a_pending_release_names_its_version_on_the_button(qapp):
    clicks = []
    dialog = SettingsDialog(
        AppConfig(), on_update=lambda: clicks.append(True),
        pending_update_version="1.4.0",
    )

    assert dialog.update_button.isEnabled() is True
    assert dialog.update_button.text() == "Update to v1.4.0 and restart"
    assert "1.4.0" in dialog.update_label.text()

    dialog.update_button.click()

    assert clicks == [True]
    assert dialog.update_button.isEnabled() is False, (
        "a second click would start a second restart"
    )


def test_the_update_controls_do_not_leak_into_the_saved_settings(qapp):
    config = AppConfig(league="Forbidden Rites")
    dialog = SettingsDialog(
        config, version="9.9.9", on_update=lambda: None,
        pending_update_version="9.9.9",
    )

    assert dialog.settings() == config


def _updatable_dialog(checks, **kwargs):
    return SettingsDialog(
        AppConfig(), on_update=lambda: None,
        on_check_update=lambda: checks.append(True), **kwargs,
    )


def test_asking_for_a_check_starts_one_and_blocks_a_second_click(qapp):
    checks = []
    dialog = _updatable_dialog(checks)

    dialog.check_button.click()
    dialog.check_button.click()

    assert checks == [True]
    assert dialog.check_button.isEnabled() is False
    assert "Checking" in dialog.update_label.text()


def test_a_found_release_becomes_installable_in_the_open_dialog(qapp):
    dialog = _updatable_dialog([])
    dialog.check_button.click()

    dialog.show_update_check("1.4.0", "")

    assert dialog.update_button.isEnabled() is True
    assert dialog.update_button.text() == "Update to v1.4.0 and restart"
    assert "1.4.0 is downloaded" in dialog.update_label.text()
    assert dialog.check_button.isEnabled() is True


def test_a_check_without_a_release_says_the_version_is_up_to_date(qapp):
    dialog = _updatable_dialog([], version="1.3.0")
    dialog.check_button.click()

    dialog.show_update_check(None, "")

    assert dialog.update_label.text() == "Version 1.3.0 is up to date."
    assert dialog.update_button.isEnabled() is False
    assert dialog.check_button.isEnabled() is True


@pytest.mark.parametrize(
    "error",
    ["Version 1.4.0 could not be downloaded.", "Could not check for updates: offline"],
)
def test_a_failed_check_or_download_is_explained_and_can_be_retried(qapp, error):
    dialog = _updatable_dialog([])
    dialog.check_button.click()

    dialog.show_update_check(None, error)

    assert dialog.update_label.text() == error
    assert dialog.update_button.isEnabled() is False
    assert dialog.check_button.isEnabled() is True


def test_a_later_empty_check_keeps_the_downloaded_release_installable(qapp):
    dialog = _updatable_dialog([], pending_update_version="1.4.0")
    dialog.check_button.click()

    dialog.show_update_check(None, "")

    assert dialog.update_button.isEnabled() is True
    assert "1.4.0 is downloaded" in dialog.update_label.text()


def test_a_check_ending_during_the_restart_does_not_reenable_anything(qapp):
    dialog = _updatable_dialog([], pending_update_version="1.4.0")
    dialog.check_button.click()
    dialog.update_button.click()

    dialog.show_update_check("1.4.0", "")

    assert dialog.update_button.isEnabled() is False
    assert dialog.check_button.isEnabled() is False


def test_a_background_check_only_speaks_up_when_it_found_a_release(qapp):
    dialog = _updatable_dialog([])
    before = dialog.update_label.text()

    dialog.show_update_check(None, "Could not check for updates: offline")
    dialog.show_update_check(None, "")
    assert dialog.update_label.text() == before

    dialog.show_update_check("1.4.0", "")
    assert dialog.update_button.isEnabled() is True

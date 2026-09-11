"""Update affordances in the settings window, which never touch the config."""

from expedition_overlay.config import AppConfig
from expedition_overlay.settings_dialog import SettingsDialog


def test_a_development_build_says_so_and_offers_no_update_button(qapp):
    dialog = SettingsDialog(AppConfig(), version="0.1.0")

    assert dialog.version_label.text() == "0.1.0"
    assert dialog.update_button is None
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

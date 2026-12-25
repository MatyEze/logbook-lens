"""Settings window: league, OCR language, hotkey and overlay appearance."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import replace

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from .config import AppConfig, OverlayStyle
from .hotkeys import MODIFIER_ALIASES, format_hotkey
from .ocr import DEFAULT_OCR_LANGUAGE
from .pricing import league_has_ended
from .version import APP_NAME, __version__

# Latin-script tags Windows ships an OCR pack for; any installed tag can be
# typed, so the list is a shortcut rather than a restriction.
SUGGESTED_OCR_LANGUAGES = (
    "en-US", "en-GB", "de-DE", "es-ES", "fr-FR", "it-IT", "pt-BR", "pl-PL",
)

CUSTOM_LEAGUE_LABEL = "Custom\u2026"


class HotkeyEdit(QLineEdit):
    """Capture the next key combination instead of typing its name."""

    def __init__(self, hotkey: str, parent=None):
        super().__init__(hotkey, parent)
        self.setReadOnly(True)
        self.setPlaceholderText("Press a key combination")

    def keyPressEvent(self, event: QKeyEvent):
        name = self._key_name(event)
        if name is None or name in MODIFIER_ALIASES:
            return
        modifiers = []
        if event.modifiers() & Qt.ControlModifier:
            modifiers.append("ctrl")
        if event.modifiers() & Qt.AltModifier:
            modifiers.append("alt")
        if event.modifiers() & Qt.ShiftModifier:
            modifiers.append("shift")
        self.setText(format_hotkey(modifiers, name))

    @staticmethod
    def _key_name(event: QKeyEvent) -> str | None:
        text = event.text().strip().lower()
        if text and text.isprintable() and text.isalnum():
            return text
        name = {
            Qt.Key_F1: "f1", Qt.Key_F2: "f2", Qt.Key_F3: "f3", Qt.Key_F4: "f4",
            Qt.Key_F5: "f5", Qt.Key_F6: "f6", Qt.Key_F7: "f7", Qt.Key_F8: "f8",
            Qt.Key_F9: "f9", Qt.Key_F10: "f10", Qt.Key_F11: "f11", Qt.Key_F12: "f12",
        }.get(Qt.Key(event.key()))
        return name


class _LeagueRelay(QObject):
    """Carry the fetched leagues from the worker thread to the UI thread.

    The worker holds this relay and never the dialog, so a slow answer can
    neither keep a closed dialog alive nor reach one that is already gone.
    """

    loaded = Signal(object)

    def start(self, load_leagues: Callable[[], tuple[str, ...]]) -> None:
        threading.Thread(target=self._run, args=(load_leagues,), daemon=True).start()

    def _run(self, load_leagues: Callable[[], tuple[str, ...]]) -> None:
        try:
            leagues = load_leagues()
        except Exception:  # noqa: BLE001 - without a list the dialog stays usable
            return
        self.loaded.emit(leagues)


class SettingsDialog(QDialog):
    """Edit the stored configuration; the caller decides when to persist it."""

    def __init__(
        self,
        config: AppConfig,
        parent=None,
        *,
        load_leagues: Callable[[], tuple[str, ...]] | None = None,
        on_set_region=None,
        version: str | None = None,
        on_update=None,
        on_check_update=None,
        pending_update_version: str | None = None,
    ):
        super().__init__(parent)
        self._config = config
        self.setWindowTitle(f"{APP_NAME} settings")
        self.setMinimumWidth(420)

        root = QVBoxLayout(self)
        form = QFormLayout()
        # Attached before it is filled: a row made visible without a parent
        # would open as its own window.
        root.addLayout(form)

        self.version_label = QLabel(version or __version__)
        form.addRow("Version:", self.version_label)

        # Each entry carries the plain league name as its data; the custom
        # entry, always the last one, carries none.
        self.league_combo = QComboBox()
        if not config.league_custom:
            self.league_combo.addItem(config.league, config.league)
        self.league_combo.addItem(CUSTOM_LEAGUE_LABEL)
        form.addRow("League:", self.league_combo)
        self.custom_league_edit = QLineEdit(
            config.league if config.league_custom else "",
        )
        self.custom_league_edit.setPlaceholderText("League name")
        form.addRow("Custom league:", self.custom_league_edit)
        self.league_hint = QLabel(
            "This league has ended: its prices are frozen. Choose another one.",
        )
        self.league_hint.setWordWrap(True)
        form.addRow("", self.league_hint)
        self._form = form
        self._ended_league: str | None = None
        self.league_combo.currentIndexChanged.connect(self._update_league_rows)
        self._update_league_rows()
        if load_leagues is not None:
            self._league_relay = _LeagueRelay()
            self._league_relay.loaded.connect(self._add_leagues)
            self._league_relay.start(load_leagues)

        self.language_combo = QComboBox()
        self.language_combo.setEditable(True)
        self.language_combo.addItems(SUGGESTED_OCR_LANGUAGES)
        self.language_combo.setCurrentText(config.ocr_language or DEFAULT_OCR_LANGUAGE)
        form.addRow("OCR language:", self.language_combo)

        self.hotkey_edit = HotkeyEdit(config.hotkey)
        form.addRow("Scan hotkey:", self.hotkey_edit)

        self.opacity_spin = QDoubleSpinBox()
        self.opacity_spin.setRange(0.1, 1.0)
        self.opacity_spin.setSingleStep(0.05)
        self.opacity_spin.setValue(config.overlay.opacity)
        form.addRow("Overlay opacity:", self.opacity_spin)

        self.font_spin = QSpinBox()
        self.font_spin.setRange(8, 48)
        self.font_spin.setValue(config.overlay.font_size)
        form.addRow("Overlay font size:", self.font_spin)

        self.region_label = QLabel(self._region_text(config))
        root.addWidget(self.region_label)
        if on_set_region is not None:
            region_button = QPushButton("Set reward region...")
            region_button.clicked.connect(lambda: self._set_region(on_set_region))
            root.addWidget(region_button)

        # Updates are reported, never edited, so they stay out of settings().
        self.update_button: QPushButton | None = None
        self.check_button: QPushButton | None = None
        self._pending_update_version = pending_update_version
        self._checking = False
        self._restarting = False
        self.update_label = QLabel(
            self._update_text(on_update, pending_update_version),
        )
        self.update_label.setWordWrap(True)
        root.addWidget(self.update_label)
        if on_update is not None:
            update_row = QHBoxLayout()
            self.update_button = QPushButton()
            self._refresh_update_button()
            self.update_button.clicked.connect(lambda: self._apply_update(on_update))
            update_row.addWidget(self.update_button)
            if on_check_update is not None:
                self.check_button = QPushButton("Check for updates")
                self.check_button.clicked.connect(
                    lambda: self._check_update(on_check_update),
                )
                update_row.addWidget(self.check_button)
            root.addLayout(update_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Save | QDialogButtonBox.Cancel, parent=self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def settings(self) -> AppConfig:
        """Return the edited configuration."""
        league, league_custom = self._selected_league()
        return replace(
            self._config,
            league=league,
            league_custom=league_custom,
            ocr_language=(
                self.language_combo.currentText().strip() or DEFAULT_OCR_LANGUAGE
            ),
            hotkey=self.hotkey_edit.text().strip() or self._config.hotkey,
            overlay=OverlayStyle(
                opacity=self.opacity_spin.value(),
                font_size=self.font_spin.value(),
            ),
        )

    @Slot(object)
    def _add_leagues(self, leagues: tuple[str, ...]) -> None:
        """List the live leagues in their own order around the current choice.

        Inserting instead of rebuilding keeps whatever is selected selected.
        """
        position = 0
        for league in leagues:
            index = self.league_combo.findText(league, Qt.MatchFixedString)
            if index < 0:
                index = position
                self.league_combo.insertItem(index, league, league)
            position = index + 1
        # An ended league stays selected: saving an unrelated setting must not
        # change the league behind the user's back.
        configured = self._config.league
        if league_has_ended(configured, leagues, custom=self._config.league_custom):
            self._ended_league = configured
            self.league_combo.setItemText(
                self.league_combo.findData(configured), f"{configured} (ended)",
            )
            self._update_league_rows()

    def _custom_league_selected(self) -> bool:
        return self.league_combo.currentIndex() == self.league_combo.count() - 1

    def _selected_league(self) -> tuple[str, bool]:
        """Return the chosen league and whether it was typed by hand."""
        if not self._custom_league_selected():
            return self.league_combo.currentData(), False
        typed = self.custom_league_edit.text().strip()
        if typed:
            return typed, True
        return self._config.league, self._config.league_custom

    def _update_league_rows(self) -> None:
        self._form.setRowVisible(
            self.custom_league_edit, self._custom_league_selected(),
        )
        self._form.setRowVisible(
            self.league_hint,
            self._ended_league is not None
            and self.league_combo.currentData() == self._ended_league,
        )

    @staticmethod
    def _update_text(on_update, pending_update_version: str | None) -> str:
        if on_update is None:
            return "Updates unavailable (development build)."
        if pending_update_version:
            return f"Version {pending_update_version} is downloaded and ready."
        return "No update is pending. New releases are checked every two hours."

    def _refresh_update_button(self) -> None:
        version = self._pending_update_version
        self.update_button.setText(
            f"Update to v{version} and restart" if version else "Update and restart"
        )
        self.update_button.setEnabled(version is not None)

    def _check_update(self, on_check_update) -> None:
        """Ask the caller for a check; show_update_check() gets the answer."""
        self._checking = True
        self.check_button.setEnabled(False)
        self.update_label.setText("Checking for updates...")
        on_check_update()

    @Slot(object, str)
    def show_update_check(self, version: str | None, error: str) -> None:
        """Show how a check ended.

        A background check only speaks up when it found a release; an empty or
        failed one is shown only to a user who asked for it.
        """
        if self.update_button is None or self._restarting:
            return
        if version is None and not self._checking:
            return
        self._checking = False
        if self.check_button is not None:
            self.check_button.setEnabled(True)
        if version is not None:
            self._pending_update_version = version
            self._refresh_update_button()
        # A release that is already downloaded stays installable whatever a
        # later check says.
        pending = self._pending_update_version
        if error:
            self.update_label.setText(error)
        elif pending:
            self.update_label.setText(
                f"Version {pending} is downloaded and ready.",
            )
        else:
            self.update_label.setText(
                f"Version {self.version_label.text()} is up to date.",
            )

    def _apply_update(self, on_update) -> None:
        """Hand the restart to the caller and stop inviting a second click."""
        self._restarting = True
        if self.check_button is not None:
            self.check_button.setEnabled(False)
        if self.update_button is not None:
            self.update_button.setEnabled(False)
            self.update_button.setText("Restarting...")
        self.update_label.setText("Installing the update and restarting...")
        on_update()

    def _set_region(self, on_set_region) -> None:
        region = on_set_region(self)
        if region is None:
            return
        self._config = replace(self._config, region=region)
        self.region_label.setText(self._region_text(self._config))

    @staticmethod
    def _region_text(config: AppConfig) -> str:
        if not config.region:
            return "Reward region: not set"
        return (
            "Reward region: {left:.3f}, {top:.3f} to {right:.3f}, {bottom:.3f}"
            .format(**config.region)
        )

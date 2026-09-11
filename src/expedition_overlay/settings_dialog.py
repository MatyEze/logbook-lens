"""Settings window: league, OCR language, hotkey and overlay appearance."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from .config import AppConfig, OverlayStyle
from .hotkeys import MODIFIER_ALIASES, format_hotkey
from .ocr import DEFAULT_OCR_LANGUAGE
from .version import APP_NAME, __version__

# Latin-script tags Windows ships an OCR pack for; any installed tag can be
# typed, so the list is a shortcut rather than a restriction.
SUGGESTED_OCR_LANGUAGES = (
    "en-US", "en-GB", "de-DE", "es-ES", "fr-FR", "it-IT", "pt-BR", "pl-PL",
)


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


class SettingsDialog(QDialog):
    """Edit the stored configuration; the caller decides when to persist it."""

    def __init__(
        self,
        config: AppConfig,
        parent=None,
        *,
        on_set_region=None,
        version: str | None = None,
        on_update=None,
        pending_update_version: str | None = None,
    ):
        super().__init__(parent)
        self._config = config
        self.setWindowTitle(f"{APP_NAME} settings")
        self.setMinimumWidth(420)

        root = QVBoxLayout(self)
        form = QFormLayout()

        self.version_label = QLabel(version or __version__)
        form.addRow("Version:", self.version_label)

        self.league_edit = QLineEdit(config.league)
        form.addRow("League:", self.league_edit)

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
        root.addLayout(form)

        self.region_label = QLabel(self._region_text(config))
        root.addWidget(self.region_label)
        if on_set_region is not None:
            region_button = QPushButton("Set reward region...")
            region_button.clicked.connect(lambda: self._set_region(on_set_region))
            root.addWidget(region_button)

        # Updates are reported, never edited, so they stay out of settings().
        self.update_button: QPushButton | None = None
        self.update_label = QLabel(
            self._update_text(on_update, pending_update_version),
        )
        root.addWidget(self.update_label)
        if on_update is not None:
            self.update_button = QPushButton(
                "Update to v{0} and restart".format(pending_update_version)
                if pending_update_version
                else "Update and restart"
            )
            self.update_button.setEnabled(pending_update_version is not None)
            self.update_button.clicked.connect(lambda: self._apply_update(on_update))
            root.addWidget(self.update_button)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Save | QDialogButtonBox.Cancel, parent=self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def settings(self) -> AppConfig:
        """Return the edited configuration."""
        return replace(
            self._config,
            league=self.league_edit.text().strip() or self._config.league,
            ocr_language=(
                self.language_combo.currentText().strip() or DEFAULT_OCR_LANGUAGE
            ),
            hotkey=self.hotkey_edit.text().strip() or self._config.hotkey,
            overlay=OverlayStyle(
                opacity=self.opacity_spin.value(),
                font_size=self.font_spin.value(),
            ),
        )

    @staticmethod
    def _update_text(on_update, pending_update_version: str | None) -> str:
        if on_update is None:
            return "Updates unavailable (development build)."
        if pending_update_version:
            return f"Version {pending_update_version} is downloaded and ready."
        return "No update is pending. New releases are checked every two hours."

    def _apply_update(self, on_update) -> None:
        """Hand the restart to the caller and stop inviting a second click."""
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

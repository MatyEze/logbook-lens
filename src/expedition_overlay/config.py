"""User settings, stored as JSON under the roaming application data folder.

Reads are defensive on purpose: a hand-edited or partially written file must
degrade to defaults rather than stop the tool from starting.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

APP_DIR_NAME = "logbook-lens"
CONFIG_FILE_NAME = "config.json"

DEFAULT_HOTKEY = "alt+e"
DEFAULT_LEAGUE = "Standard"
DEFAULT_OCR_LANGUAGE = "en-US"
DEFAULT_OVERLAY_OPACITY = 0.75
DEFAULT_OVERLAY_FONT_SIZE = 14

_MIN_OPACITY = 0.1
_MAX_OPACITY = 1.0
_MIN_FONT_SIZE = 8
_MAX_FONT_SIZE = 48


def default_config_path() -> Path:
    """Return ``%APPDATA%/logbook-lens/config.json``."""
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base) / APP_DIR_NAME / CONFIG_FILE_NAME


@dataclass(frozen=True)
class OverlayStyle:
    opacity: float = DEFAULT_OVERLAY_OPACITY
    font_size: int = DEFAULT_OVERLAY_FONT_SIZE


@dataclass(frozen=True)
class AppConfig:
    """Everything the tool needs to run, with usable defaults for every field."""

    hotkey: str = DEFAULT_HOTKEY
    league: str = DEFAULT_LEAGUE
    # Typed by hand rather than picked from poe.ninja's list of live leagues.
    league_custom: bool = False
    ocr_language: str = DEFAULT_OCR_LANGUAGE
    region: dict[str, float] | None = None
    ocr_helper_path: str | None = None
    overlay: OverlayStyle = field(default_factory=OverlayStyle)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: object) -> "AppConfig":
        if not isinstance(payload, dict):
            return cls()
        overlay = payload.get("overlay")
        overlay = overlay if isinstance(overlay, dict) else {}
        return cls(
            hotkey=_text(payload.get("hotkey"), DEFAULT_HOTKEY),
            league=_text(payload.get("league"), DEFAULT_LEAGUE),
            league_custom=payload.get("league_custom") is True,
            ocr_language=_text(payload.get("ocr_language"), DEFAULT_OCR_LANGUAGE),
            region=_region(payload.get("region")),
            ocr_helper_path=_optional_text(payload.get("ocr_helper_path")),
            overlay=OverlayStyle(
                opacity=_number(
                    overlay.get("opacity"), DEFAULT_OVERLAY_OPACITY,
                    _MIN_OPACITY, _MAX_OPACITY,
                ),
                font_size=int(_number(
                    overlay.get("font_size"), DEFAULT_OVERLAY_FONT_SIZE,
                    _MIN_FONT_SIZE, _MAX_FONT_SIZE,
                )),
            ),
        )


def _text(value: object, fallback: str) -> str:
    text = str(value).strip() if isinstance(value, str) else ""
    return text or fallback


def _optional_text(value: object) -> str | None:
    text = str(value).strip() if isinstance(value, str) else ""
    return text or None


def _number(value: object, fallback: float, minimum: float, maximum: float) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return fallback
    return max(minimum, min(maximum, number))


def _region(value: object) -> dict[str, float] | None:
    if not isinstance(value, dict):
        return None
    try:
        return {key: float(value[key]) for key in ("left", "top", "right", "bottom")}
    except (KeyError, TypeError, ValueError):
        return None


def load_config(path: Path | None = None) -> AppConfig:
    """Load the stored settings, falling back to defaults on any read problem."""
    source = path or default_config_path()
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return AppConfig()
    return AppConfig.from_dict(payload)


def league_is_unset(path: Path | None = None) -> bool:
    """Tell a first run apart from a stored league that equals the default.

    An unreadable file is not a first run: treating it as one would overwrite
    settings the user could still repair by hand.
    """
    source = path or default_config_path()
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return True
    except (OSError, ValueError):
        return False
    return isinstance(payload, dict) and not _text(payload.get("league"), "")


def save_config(
    config: AppConfig, path: Path | None = None, *, omit_league: bool = False,
) -> Path:
    """Write the settings atomically so a crash cannot truncate the file.

    ``omit_league`` keeps a league nobody chose out of the file, so the next
    start still knows it has to be resolved.
    """
    target = path or default_config_path()
    payload = config.to_dict()
    if omit_league:
        del payload["league"]
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(target)
    return target


def with_region(config: AppConfig, region: dict[str, float] | None) -> AppConfig:
    return replace(config, region=region)

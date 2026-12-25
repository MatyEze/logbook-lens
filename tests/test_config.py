import json

from expedition_overlay.config import (
    DEFAULT_HOTKEY,
    DEFAULT_LEAGUE,
    DEFAULT_OCR_LANGUAGE,
    AppConfig,
    OverlayStyle,
    default_config_path,
    league_is_unset,
    load_config,
    save_config,
)


def test_defaults_cover_every_field():
    config = AppConfig()

    assert config.hotkey == DEFAULT_HOTKEY
    assert config.league == DEFAULT_LEAGUE
    assert config.ocr_language == DEFAULT_OCR_LANGUAGE
    assert config.region is None
    assert config.ocr_helper_path is None
    assert config.overlay == OverlayStyle()


def test_default_path_lives_under_the_roaming_app_data_folder(monkeypatch):
    monkeypatch.setenv("APPDATA", r"C:\Users\test\AppData\Roaming")

    path = default_config_path()

    assert path.name == "config.json"
    assert path.parent.name == "logbook-lens"


def test_settings_survive_a_save_and_load_round_trip(tmp_path):
    path = tmp_path / "config.json"
    config = AppConfig(
        hotkey="ctrl+shift+e",
        league="Forbidden Rites",
        league_custom=True,
        ocr_language="en-GB",
        region={"left": 0.1, "top": 0.2, "right": 0.4, "bottom": 0.8},
        ocr_helper_path=r"C:\tools\ExpeditionWindowsOcr.exe",
        overlay=OverlayStyle(opacity=0.9, font_size=18),
    )

    save_config(config, path)

    assert load_config(path) == config


def test_a_missing_or_broken_file_falls_back_to_defaults(tmp_path):
    missing = tmp_path / "missing.json"
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")

    assert load_config(missing) == AppConfig()
    assert load_config(broken) == AppConfig()


def test_a_config_without_the_custom_league_flag_is_not_custom():
    assert AppConfig.from_dict({"league": "Standard"}).league_custom is False
    assert AppConfig.from_dict({"league_custom": "yes"}).league_custom is False


def test_only_a_config_without_a_league_counts_as_unset(tmp_path):
    path = tmp_path / "config.json"
    assert league_is_unset(path)

    path.write_text('{"hotkey": "alt+e"}', encoding="utf-8")
    assert league_is_unset(path)

    save_config(AppConfig(), path)
    assert not league_is_unset(path), "a stored default is still a stored league"

    save_config(AppConfig(), path, omit_league=True)
    assert league_is_unset(path)

    path.write_text("{not json", encoding="utf-8")
    assert not league_is_unset(path), "a repairable file must not be overwritten"


def test_out_of_range_and_wrong_typed_values_are_repaired(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({
            "hotkey": "   ",
            "league": 12,
            "ocr_language": None,
            "region": {"left": "x"},
            "ocr_helper_path": "",
            "overlay": {"opacity": 5.0, "font_size": 500},
        }),
        encoding="utf-8",
    )

    config = load_config(path)

    assert config.hotkey == DEFAULT_HOTKEY
    assert config.league == DEFAULT_LEAGUE
    assert config.ocr_language == DEFAULT_OCR_LANGUAGE
    assert config.region is None
    assert config.ocr_helper_path is None
    assert config.overlay == OverlayStyle(opacity=1.0, font_size=48)


def test_saving_creates_the_folder_and_leaves_no_temporary_file(tmp_path):
    path = tmp_path / "nested" / "config.json"

    save_config(AppConfig(), path)

    assert path.is_file()
    assert sorted(item.name for item in path.parent.iterdir()) == ["config.json"]

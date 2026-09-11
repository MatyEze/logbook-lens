"""Bundled-data lookup, checked against the three layouts it has to serve."""

from pathlib import Path

from expedition_overlay import resources
from expedition_overlay.matching import DEFAULT_ITEMS_PATH
from expedition_overlay.overlay import exalted_icon_path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_the_source_checkout_resolves_its_own_bundled_files():
    assert resources.SOURCE_ROOT == PROJECT_ROOT
    assert resources.resource_root() == PROJECT_ROOT
    assert exalted_icon_path().is_file()
    assert DEFAULT_ITEMS_PATH.is_file()


def test_a_frozen_layout_next_to_the_executable_wins(tmp_path, monkeypatch):
    frozen = tmp_path / "app"
    (frozen / "assets" / "icons").mkdir(parents=True)
    (frozen / "assets" / "icons" / "ExaltedOrb2.png").write_bytes(b"png")
    monkeypatch.setattr(resources.sys, "executable", str(frozen / "app.exe"))

    assert resources.resource_root() == frozen
    assert resources.resource_path("assets", "icons", "ExaltedOrb2.png") == (
        frozen / "assets" / "icons" / "ExaltedOrb2.png"
    )


def test_a_onefile_extraction_directory_is_used_when_the_exe_dir_has_nothing(
    tmp_path, monkeypatch,
):
    extracted = tmp_path / "_MEI12345"
    (extracted / "assets").mkdir(parents=True)
    (extracted / "data").mkdir()
    (extracted / "data" / "expedition_ocr_items.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(resources.sys, "executable", str(tmp_path / "empty" / "app.exe"))
    monkeypatch.setattr(resources.sys, "_MEIPASS", str(extracted), raising=False)

    assert resources.resource_root() == extracted
    assert resources.resource_path("data", "expedition_ocr_items.json") == (
        extracted / "data" / "expedition_ocr_items.json"
    )


def test_a_missing_file_resolves_under_the_source_root_so_the_error_names_it(
    tmp_path, monkeypatch,
):
    monkeypatch.setattr(resources.sys, "executable", str(tmp_path / "app.exe"))

    missing = resources.resource_path("data", "nothing-here.json")

    assert missing == PROJECT_ROOT / "data" / "nothing-here.json"
    assert not missing.exists()

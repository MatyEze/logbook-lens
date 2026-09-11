import base64
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PySide6.QtGui import QColor, QImage

from expedition_overlay import ocr
from expedition_overlay.ocr import (
    DEFAULT_OCR_LANGUAGE,
    OCR_MAX_IMAGE_DIMENSION,
    OCR_TARGET_TEXT_HEIGHT,
    RowBand,
    WindowsOcrServer,
    detect_reward_cards,
    detect_row_bands,
    find_ocr_helper,
    image_gray_channel,
    mask_likely_reward_icons,
    ocr_helper_command,
    ocr_language_available,
    otsu_threshold,
    prepare_qimage_rows,
    prepare_retry_row_images,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _black_ink_height(image_bytes: bytes) -> int:
    image = QImage.fromData(image_bytes, "BMP").convertToFormat(
        QImage.Format.Format_Grayscale8
    )
    rows = [
        y for y in range(image.height())
        if any(image.pixelColor(x, y).red() < 128 for x in range(image.width()))
    ]
    return rows[-1] - rows[0] + 1 if rows else 0


def _card_image(bands, *, width=220, height=100, card_width=None) -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGB888)
    image.fill(QColor(50, 50, 50))
    for top, bottom in bands:
        for y in range(top, bottom):
            for x in range(card_width or width):
                image.setPixelColor(x, y, QColor(200, 200, 200))
    return image


def _gray_channels(bands, width, height, *, card_width=None, background=50, card=200):
    gray = [background] * (width * height)
    for top, bottom in bands:
        for y in range(top, bottom):
            for x in range(card_width or width):
                gray[y * width + x] = card
    return gray


# -- toolkit independent algorithms ----------------------------------------


def test_otsu_threshold_separates_dark_text_from_a_light_background():
    assert 20 <= otsu_threshold(([20] * 40) + ([230] * 160)) < 230


def test_detect_row_bands_merges_small_vertical_gaps_and_adds_padding():
    width, height = 20, 30
    binary = [0] * (width * height)
    for y in (5, 6, 7, 9, 10, 11, 20, 21, 22, 23, 24):
        for x in range(3, 10):
            binary[y * width + x] = 1

    assert detect_row_bands(binary, width, height, max_blank_gap=2, padding=2) == [
        RowBand(3, 14), RowBand(18, 27),
    ]


def test_detect_reward_cards_ignores_the_header_and_a_clipped_bottom_card():
    width, height = 100, 180
    gray = [50] * (width * height)
    for top, bottom, right in ((10, 50, 46), (65, 105, 55), (112, 152, 55), (159, 175, 55)):
        for y in range(top, bottom):
            for x in range(right):
                gray[y * width + x] = 200

    panel_width, bands = detect_reward_cards(gray, width, height)

    assert panel_width == 100
    assert bands == [RowBand(65, 105), RowBand(112, 152)]


def test_detect_reward_cards_merges_a_one_pixel_split_inside_a_tall_card():
    width, height = 100, 220
    gray = _gray_channels(((50, 100), (101, 145)), width, height)

    _panel_width, bands = detect_reward_cards(gray, width, height)

    assert bands == [RowBand(50, 145)]


def test_detect_reward_cards_drops_a_band_that_reaches_the_bottom_edge():
    width, height = 100, 220
    gray = _gray_channels(((50, 100), (101, 145), (150, height)), width, height)

    _panel_width, bands = detect_reward_cards(gray, width, height)

    assert bands == [RowBand(50, 145)]


def test_detect_reward_cards_keeps_mixed_card_heights_with_thin_gaps():
    width, height = 120, 300
    expected = [RowBand(10, 90), RowBand(93, 133), RowBand(136, 216)]
    gray = _gray_channels(
        [(band.top, band.bottom) for band in expected], width, height,
        background=45, card=195,
    )

    _panel_width, bands = detect_reward_cards(gray, width, height)

    assert bands == expected


def test_detect_reward_cards_scans_past_a_large_blank_area():
    width, height = 120, 300
    expected = [RowBand(10, 50), RowBand(210, 250)]
    gray = _gray_channels(
        [(band.top, band.bottom) for band in expected], width, height,
        background=45, card=195,
    )

    _panel_width, bands = detect_reward_cards(gray, width, height)

    assert bands == expected


def test_icon_mask_removes_a_large_square_without_erasing_small_text():
    width, height = 120, 60
    binary = [0] * (width * height)
    for x in range(5, 40):
        binary[5 * width + x] = 1
        binary[39 * width + x] = 1
    for y in range(5, 40):
        binary[y * width + 5] = 1
        binary[y * width + 39] = 1
    for y in range(22, 32):
        for x in range(75, 82):
            binary[y * width + x] = 1

    mask_likely_reward_icons(binary, width, height)

    assert not any(binary[y * width + x] for y in range(4, 41) for x in range(4, 41))
    assert any(binary[y * width + x] for y in range(22, 32) for x in range(75, 82))


# -- Qt image adapters ------------------------------------------------------


def test_image_gray_channel_reads_exact_rec601_luminance(qapp):
    image = QImage(2, 1, QImage.Format.Format_RGB888)
    image.setPixelColor(0, 0, QColor(10, 20, 30))
    image.setPixelColor(1, 0, QColor(255, 255, 255))

    width, height, gray = image_gray_channel(image)

    assert (width, height) == (2, 1)
    assert list(gray) == [round(0.299 * 10 + 0.587 * 20 + 0.114 * 30), 255]


def test_prepare_qimage_rows_keeps_row_images_in_memory(qapp):
    prepared = prepare_qimage_rows(_card_image(((10, 40), (50, 80))))

    assert prepared.bands == (RowBand(10, 40), RowBand(50, 80))
    assert len(prepared.images) == 2
    assert all(data.startswith(b"BM") for data in prepared.images)


def test_prepare_qimage_rows_uses_the_supplied_panel_crop_width(qapp):
    image = _card_image(((20, 60),), card_width=60)

    prepared = prepare_qimage_rows(image.copy(0, 0, 60, 100))

    assert prepared.panel_width == 60
    assert prepared.bands == (RowBand(20, 60),)


def test_prepare_qimage_rows_normalizes_different_source_text_heights(qapp):
    def make_image(card_height: int, text_height: int) -> QImage:
        image = QImage(220, card_height + 20, QImage.Format.Format_RGB888)
        image.fill(QColor(50, 50, 50))
        for y in range(10, card_height + 10):
            for x in range(220):
                image.setPixelColor(x, y, QColor(205, 205, 205))
        text_top = 10 + (card_height - text_height) // 2
        for y in range(text_top, text_top + text_height):
            for x in range(100, 180):
                image.setPixelColor(x, y, QColor(25, 25, 25))
        return image

    small = prepare_qimage_rows(make_image(40, 8))
    large = prepare_qimage_rows(make_image(80, 18))

    assert _black_ink_height(small.images[0]) == pytest.approx(
        OCR_TARGET_TEXT_HEIGHT, abs=2,
    )
    assert _black_ink_height(large.images[0]) == pytest.approx(
        OCR_TARGET_TEXT_HEIGHT, abs=2,
    )
    for image_bytes in (*small.images, *large.images):
        image = QImage.fromData(image_bytes, "BMP")
        assert image.width() <= OCR_MAX_IMAGE_DIMENSION
        assert image.height() <= OCR_MAX_IMAGE_DIMENSION


def test_prepare_retry_row_images_only_builds_the_requested_rows(qapp):
    image = _card_image(((10, 40), (50, 80)))
    for top in (10, 50):
        for y in range(top + 8, top + 18):
            for x in range(100, 180):
                image.setPixelColor(x, y, QColor(20, 20, 20))
    prepared = prepare_qimage_rows(image)

    with patch.object(
        ocr, "prepare_row_image", wraps=ocr.prepare_row_image,
    ) as prepare_row:
        retries = prepare_retry_row_images(prepared, [1])

    assert tuple(retries) == (1,)
    assert len(retries[1]) == 3
    assert all(data.startswith(b"BM") for data in retries[1])
    assert retries[1][1] != prepared.images[1]
    assert prepare_row.call_args_list[0].kwargs["threshold_mode"] == "adaptive"
    assert prepare_row.call_args_list[1].kwargs["target_text_height"] == (
        ocr.OCR_RETRY_LARGE_TEXT_HEIGHT
    )
    assert prepare_row.call_args_list[2].kwargs["mask_icons"] is True


def test_prepare_retry_row_images_rejects_an_out_of_range_row(qapp):
    prepared = prepare_qimage_rows(_card_image(((10, 40),)))

    with pytest.raises(IndexError):
        prepare_retry_row_images(prepared, [5])


# -- helper discovery and process protocol ----------------------------------


def test_helper_discovery_prefers_the_configured_path(tmp_path, monkeypatch):
    helper = tmp_path / "ExpeditionWindowsOcr.exe"
    helper.write_bytes(b"test")

    assert find_ocr_helper(str(helper)) == helper

    monkeypatch.setenv(ocr.HELPER_ENV_VAR, str(helper))
    assert find_ocr_helper() == helper


def test_helper_discovery_reports_a_missing_configured_path(tmp_path):
    with pytest.raises(RuntimeError, match="not found"):
        find_ocr_helper(str(tmp_path / "missing.exe"))


def test_helper_discovery_prefers_the_bundled_build_over_a_development_build(
    tmp_path, monkeypatch,
):
    bundled = tmp_path / ocr.BUNDLED_HELPER_DIR / f"{ocr.HELPER_NAME}.exe"
    bundled.parent.mkdir()
    bundled.write_bytes(b"test")
    monkeypatch.delenv(ocr.HELPER_ENV_VAR, raising=False)
    monkeypatch.setattr(ocr, "resource_path", lambda *parts: tmp_path.joinpath(*parts))

    assert find_ocr_helper() == bundled


def test_helper_discovery_falls_back_to_the_development_build(tmp_path, monkeypatch):
    monkeypatch.delenv(ocr.HELPER_ENV_VAR, raising=False)
    monkeypatch.setattr(ocr, "resource_path", lambda *parts: tmp_path.joinpath(*parts))

    helper = find_ocr_helper()

    assert helper.is_relative_to(PROJECT_ROOT / "tools")


def test_helper_discovery_finds_the_release_build():
    helper = find_ocr_helper()

    assert helper.name.startswith("ExpeditionWindowsOcr")
    assert helper.is_file()


def test_an_exe_build_does_not_need_dotnet(tmp_path):
    helper = tmp_path / "ExpeditionWindowsOcr.exe"

    assert ocr_helper_command(helper) == [str(helper)]


def test_a_dll_build_is_launched_through_dotnet(tmp_path, monkeypatch):
    helper = tmp_path / "ExpeditionWindowsOcr.dll"
    monkeypatch.setattr(ocr.shutil, "which", lambda _name: "dotnet")

    assert ocr_helper_command(helper) == ["dotnet", str(helper)]


def test_language_check_passes_the_requested_tag(tmp_path, monkeypatch):
    helper = tmp_path / "ExpeditionWindowsOcr.exe"
    calls = []
    monkeypatch.setattr(ocr.sys, "platform", "win32")
    monkeypatch.setattr(ocr, "find_ocr_helper", lambda _path=None: helper)
    monkeypatch.setattr(
        ocr.subprocess, "run",
        lambda command, **_kwargs: calls.append(command)
        or SimpleNamespace(returncode=0, stdout="", stderr=""),
    )

    assert ocr_language_available()
    assert calls == [[str(helper), "--check", DEFAULT_OCR_LANGUAGE]]


def test_the_real_helper_reports_the_english_language_pack():
    # The tool is Windows only, and en-US is its documented requirement.
    assert ocr_language_available("en-US") is True


def test_a_missing_language_pack_produces_an_actionable_message():
    message = str(ocr.missing_language_error("ja-JP"))

    assert "ja-JP" in message
    assert "Optical character recognition" in message


def test_ocr_server_reuses_one_process_for_multiple_batches(monkeypatch):
    server = WindowsOcrServer()
    starts = []

    class FakeStdin:
        def write(self, line):
            request = json.loads(line)
            texts = [
                base64.b64decode(value).decode("ascii")
                for value in request["Images"]
            ]
            server._responses.put(json.dumps({"id": request["Id"], "texts": texts}))

        def flush(self):
            pass

    process = SimpleNamespace(stdin=FakeStdin(), poll=lambda: None)

    def ensure_started():
        if server._process is None:
            starts.append(True)
            server._process = process

    monkeypatch.setattr(server, "_ensure_started", ensure_started)

    assert server.recognize([b"first"]) == ["first"]
    assert server.recognize([b"second"]) == ["second"]
    assert len(starts) == 1


def test_ocr_server_restarts_once_after_a_failure(monkeypatch):
    server = WindowsOcrServer()
    calls = []
    stops = []

    def recognize_once(_images):
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError("stopped")
        return ["ok"]

    monkeypatch.setattr(server, "_recognize_once", recognize_once)
    monkeypatch.setattr(server, "_stop_process", lambda **_kwargs: stops.append(True))

    assert server.recognize([b"image"]) == ["ok"]
    assert len(calls) == 2
    assert len(stops) == 1


def test_ocr_server_cleans_up_a_failed_start(monkeypatch):
    server = WindowsOcrServer()
    stops = []
    monkeypatch.setattr(
        server, "_ensure_started",
        lambda: (_ for _ in ()).throw(RuntimeError("startup failed")),
    )
    monkeypatch.setattr(server, "_stop_process", lambda **_kwargs: stops.append(True))

    with pytest.raises(RuntimeError, match="startup failed"):
        server.start()

    assert stops == [True]


def test_ocr_server_defaults_to_english():
    assert WindowsOcrServer().language == "en-US"
    assert WindowsOcrServer("de-DE").language == "de-DE"


def test_the_bundled_helper_is_language_agnostic():
    source = (
        PROJECT_ROOT / "tools" / "ExpeditionWindowsOcr" / "Program.cs"
    ).read_text(encoding="utf-8")

    assert '"--server"' in source
    assert "new Language(languageTag)" in source
    assert "InMemoryRandomAccessStream" in source
    assert 'string.Join("\\n", result.Lines.Select' in source

from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QImage

from expedition_overlay.capture import (
    capture_rect_for_region,
    normalized_region_from_selection,
    path_of_exile_client_rect,
    reward_cards_still_visible,
    valid_normalized_region,
)
from expedition_overlay.ocr import RowBand

CLIENT = QRect(100, 200, 1920, 1080)


def _panel_image(bands, *, width=120, height=120) -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGB888)
    image.fill(QColor(20, 20, 20))
    for band in bands:
        for y in range(band.top, band.bottom):
            for x in range(width // 2):
                image.setPixelColor(x, y, QColor(190, 190, 190))
    return image


def test_capture_rect_maps_a_saved_region_onto_the_live_client():
    region = {"left": 0.02, "top": 0.12, "right": 0.32, "bottom": 0.88}

    assert capture_rect_for_region(CLIENT, region) == QRect(138, 330, 576, 821)


def test_capture_rect_rejects_a_missing_or_tiny_region():
    assert valid_normalized_region(None) is None
    assert capture_rect_for_region(CLIENT, None) is None
    assert capture_rect_for_region(
        CLIENT, {"left": 0.1, "top": 0.1, "right": 0.12, "bottom": 0.9},
    ) is None
    assert capture_rect_for_region(
        CLIENT, {"left": 0.5, "top": 0.1, "right": 0.1, "bottom": 0.9},
    ) is None


def test_a_selection_is_stored_as_resolution_independent_ratios():
    selection = QRect(CLIENT.left() + 192, CLIENT.top() + 108, 576, 540)

    region = normalized_region_from_selection(selection, CLIENT)

    assert region == {"left": 0.1, "top": 0.1, "right": 0.4, "bottom": 0.6}
    assert capture_rect_for_region(CLIENT, region) == selection


def test_a_selection_outside_the_client_or_too_small_is_refused():
    assert normalized_region_from_selection(
        QRect(0, 0, 4000, 4000), CLIENT,
    ) is None
    assert normalized_region_from_selection(
        QRect(CLIENT.left() + 10, CLIENT.top() + 10, 20, 20), CLIENT,
    ) is None


def test_card_visibility_requires_every_expected_band(qapp):
    bands = [RowBand(10, 30), RowBand(40, 60), RowBand(70, 90)]

    assert reward_cards_still_visible(_panel_image(bands), bands, 60)
    assert not reward_cards_still_visible(
        _panel_image([bands[0], bands[2]]), bands, 60,
    )


def test_card_visibility_rejects_a_uniformly_pale_world_background(qapp):
    bands = [RowBand(10, 30), RowBand(40, 60), RowBand(70, 90)]
    image = QImage(120, 120, QImage.Format.Format_RGB888)
    image.fill(QColor(20, 20, 20))
    for y in range(5, 96):
        for x in range(60):
            image.setPixelColor(x, y, QColor(190, 190, 190))

    assert not reward_cards_still_visible(image, bands, 60)


def test_card_visibility_needs_a_real_image_and_a_real_panel(qapp):
    assert not reward_cards_still_visible(QImage(), [RowBand(10, 30)], 60)
    assert not reward_cards_still_visible(_panel_image([RowBand(10, 30)]), [], 60)
    assert not reward_cards_still_visible(
        _panel_image([RowBand(10, 30)]), [RowBand(10, 30)], 0,
    )


def test_client_rect_lookup_never_raises_when_the_game_is_absent():
    # The game is not running in the test environment; the call must degrade
    # to None rather than propagate a Win32 error.
    assert path_of_exile_client_rect() is None or isinstance(
        path_of_exile_client_rect(), QRect,
    )

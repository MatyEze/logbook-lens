from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from expedition_overlay.config import DEFAULT_OVERLAY_OPACITY
from expedition_overlay.controller import RewardPriceRow
from expedition_overlay.overlay import (
    PRICE_PLATE_HORIZONTAL_PADDING,
    PRICE_TEXT_HIGHLIGHT_COLOR,
    PriceOverlay,
    exalted_icon_path,
    logbook_icon_path,
    price_label_x,
    price_plate_color,
    price_text_color,
)


def test_price_label_sits_next_to_the_panel_at_any_aspect_ratio():
    assert price_label_x(1920, 1920, 600) == 608
    assert price_label_x(3440, 3440, 600) == 608
    assert price_label_x(1920, 3840, 1200) == 608
    assert price_label_x(0, 1920, 600) == 8


def test_only_the_highlighted_row_is_green():
    assert price_text_color(RewardPriceRow(0, 1, "", None)).name() == "#ffffff"
    assert price_text_color(
        RewardPriceRow(0, 1, "", None, highlighted=True),
    ).name() == PRICE_TEXT_HIGHLIGHT_COLOR.lower()


def test_the_default_opacity_keeps_the_original_plate_translucency():
    plate = price_plate_color(DEFAULT_OVERLAY_OPACITY)

    assert (plate.red(), plate.green(), plate.blue()) == (0, 0, 0)
    assert 185 <= plate.alpha() <= 195
    assert price_plate_color(1.0).alpha() == 255
    assert price_plate_color(5.0).alpha() == 255


def test_the_bundled_exalted_icon_ships_with_the_tool():
    path = exalted_icon_path()

    assert path.name == "ExaltedOrb2.png"
    assert path.is_file()


def test_the_bundled_logbook_icon_ships_with_the_tool():
    path = logbook_icon_path()

    assert path.name == "ExpeditionLogbook5.png"
    assert path.is_file()
    assert path != exalted_icon_path(), (
        "the application icon and the price-plate icon are different images"
    )


def test_the_overlay_draws_a_translucent_plate_and_nothing_outside_it(qapp):
    overlay = PriceOverlay()
    overlay.resize(420, 120)
    overlay._source_width = 420
    overlay._source_height = 120
    overlay._panel_width = 120
    overlay._rows = [RewardPriceRow(40, 60, "5.5 ex/ea", 5.5)]
    image = QImage(overlay.size(), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)

    overlay.render(image)

    x = price_label_x(420, 420, 120)
    plate_pixel = image.pixelColor(x + PRICE_PLATE_HORIZONTAL_PADDING // 2, 50)
    outside_pixel = image.pixelColor(x - 2, 50)
    assert (plate_pixel.red(), plate_pixel.green(), plate_pixel.blue()) == (0, 0, 0)
    assert 185 <= plate_pixel.alpha() <= 195
    assert outside_pixel.alpha() == 0
    overlay.close()


def test_the_overlay_never_takes_input_from_the_game(qapp):
    overlay = PriceOverlay()

    flags = overlay.windowFlags()

    assert flags & Qt.WindowTransparentForInput
    assert flags & Qt.WindowStaysOnTopHint
    assert flags & Qt.FramelessWindowHint
    assert overlay.testAttribute(Qt.WA_TranslucentBackground)
    assert overlay.testAttribute(Qt.WA_ShowWithoutActivating)
    overlay.close()


def test_changing_the_style_updates_the_plate_and_the_font_size(qapp):
    overlay = PriceOverlay()

    overlay.set_style(opacity=1.0, font_size=22)

    assert overlay._plate_color.alpha() == 255
    assert overlay._font_size == 22
    overlay.close()

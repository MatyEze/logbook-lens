from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QFontMetrics, QImage

from expedition_overlay.config import DEFAULT_OVERLAY_OPACITY
from expedition_overlay.controller import (
    NO_PRICE_ROW_TEXT,
    ROW_STATUS_NO_PRICE,
    ROW_STATUS_UNRECOGNIZED,
    UNRECOGNIZED_ROW_TEXT,
    RewardPriceRow,
)
from expedition_overlay.overlay import (
    PRICE_PLATE_HORIZONTAL_PADDING,
    PRICE_TEXT_HIGHLIGHT_COLOR,
    STATUS_FAILURE_MAX_WIDTH_RATIO,
    STATUS_FAILURE_PREFIX,
    STATUS_KIND_FAILURE,
    STATUS_KIND_SCANNING,
    STATUS_HIGHLIGHT_PEN_WIDTH,
    STATUS_PLATE_GAP,
    STATUS_PLATE_MARGIN,
    STATUS_PLATE_MIN_OPACITY,
    STATUS_SCANNING_TEXT,
    PriceOverlay,
    detected_row_rects,
    exalted_icon_path,
    failure_status,
    logbook_icon_path,
    price_label_x,
    price_plate_color,
    price_text_color,
    scanning_status,
    scanning_text,
    status_highlight_color,
    status_plate_color,
    status_plate_rect,
)


class _Band:
    """Stands in for ocr.RowBand, which is nothing but a top and a bottom."""

    def __init__(self, top: int, bottom: int):
        self.top = top
        self.bottom = bottom


def _rendered(overlay) -> QImage:
    """Paint the overlay into a transparent image, as the compositor would."""
    image = QImage(overlay.size(), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    overlay.render(image)
    return image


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
    overlay._rows = [RewardPriceRow(40, 60, "5.5 ex/each", 5.5)]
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


def test_the_scanning_dots_cycle_from_none_back_to_none():
    assert scanning_text(0) == STATUS_SCANNING_TEXT
    assert scanning_text(1) == f"{STATUS_SCANNING_TEXT}."
    assert scanning_text(3) == f"{STATUS_SCANNING_TEXT}..."
    assert scanning_text(4) == STATUS_SCANNING_TEXT


def test_the_status_plate_sits_just_above_the_reward_region():
    anchor = QRect(100, 200, 200, 300)

    plate = status_plate_rect(800, 600, anchor, 120, 30)

    assert plate.bottom() == anchor.top() - STATUS_PLATE_GAP
    assert plate.center().x() == anchor.center().x()


def test_the_status_plate_drops_below_a_region_that_touches_the_top():
    anchor = QRect(100, 0, 200, 300)

    plate = status_plate_rect(800, 600, anchor, 120, 30)

    assert plate.top() == anchor.bottom() + STATUS_PLATE_GAP, (
        "the plate goes under the region, never over the cards it would be "
        "read back from"
    )
    assert plate.center().x() == anchor.center().x()


def test_the_status_plate_without_a_region_sits_at_the_top_center():
    plate = status_plate_rect(800, 600, None, 120, 30)

    assert plate.top() == STATUS_PLATE_MARGIN
    assert plate.center().x() == 400


def test_the_status_plate_never_leaves_the_window():
    plate = status_plate_rect(200, 600, QRect(180, 400, 40, 40), 400, 30)

    assert plate.left() == 0
    assert plate.top() >= 0


def test_the_status_plate_stays_readable_at_any_configured_opacity():
    faded = status_plate_color(STATUS_KIND_SCANNING, 0.05)
    solid = status_plate_color(STATUS_KIND_SCANNING, 1.0)
    failure = status_plate_color(STATUS_KIND_FAILURE, 0.05)

    assert faded.alpha() == round(255 * STATUS_PLATE_MIN_OPACITY)
    assert solid.alpha() == 255
    assert failure.red() > failure.green() and failure.red() > failure.blue()


def test_a_failure_status_says_the_scan_failed_and_why():
    status = failure_status("The game window could not be captured.")

    assert status.kind == STATUS_KIND_FAILURE
    assert status.text == f"{STATUS_FAILURE_PREFIX}The game window could not be captured."
    assert scanning_status().kind == STATUS_KIND_SCANNING


def test_the_scanning_plate_is_drawn_over_the_region_and_nowhere_else(qapp):
    overlay = PriceOverlay()
    overlay.resize(400, 300)
    overlay._status = scanning_status()
    overlay._status_anchor = QRect(100, 120, 200, 150)

    image = _rendered(overlay)

    plate = overlay.status_plate_geometry()
    assert plate.bottom() <= 120
    pixel = image.pixelColor(round(plate.left()) + 2, round(plate.center().y()))
    assert (pixel.red(), pixel.green(), pixel.blue()) == (0, 0, 0)
    assert pixel.alpha() >= round(255 * STATUS_PLATE_MIN_OPACITY)
    assert image.pixelColor(2, 290).alpha() == 0
    overlay.close()


def test_the_scanning_plate_grows_a_dot_on_every_tick(qapp):
    overlay = PriceOverlay()
    overlay.resize(400, 300)
    overlay._status = scanning_status()

    assert overlay.status_text() == STATUS_SCANNING_TEXT
    overlay._advance_status_dots()
    assert overlay.status_text() == f"{STATUS_SCANNING_TEXT}."
    overlay._advance_status_dots()
    assert overlay.status_text() == f"{STATUS_SCANNING_TEXT}.."
    overlay.close()


def test_the_failure_plate_is_red_and_keeps_the_message_short(qapp):
    overlay = PriceOverlay()
    overlay.resize(400, 300)
    overlay._status = failure_status("The reward region is not set. " * 6)
    overlay._status_anchor = QRect(100, 120, 200, 150)

    image = _rendered(overlay)

    plate = overlay.status_plate_geometry()
    pixel = image.pixelColor(round(plate.left()) + 2, round(plate.center().y()))
    assert pixel.red() > pixel.green() and pixel.red() > pixel.blue()
    assert pixel.red() > 100
    assert plate.width() <= (
        400 * STATUS_FAILURE_MAX_WIDTH_RATIO + PRICE_PLATE_HORIZONTAL_PADDING * 2 + 1
    ), "a long message must be elided instead of covering the panel"
    overlay.close()


def test_showing_prices_replaces_the_status_plate(qapp):
    overlay = PriceOverlay()
    overlay.resize(400, 300)
    overlay._status = scanning_status()
    overlay._status_anchor = QRect(100, 120, 200, 150)
    overlay._status_timer.start()
    plate = overlay.status_plate_geometry()

    overlay.show_prices(QRect(0, 0, 400, 300), 400, 300, 120, [])

    assert overlay._status is None
    assert overlay.status_plate_geometry() is None
    assert not overlay._status_timer.isActive()
    image = _rendered(overlay)
    assert image.pixelColor(round(plate.left()) + 2, round(plate.center().y())).alpha() == 0
    overlay.close()


def test_hiding_the_overlay_stops_the_dot_animation(qapp):
    overlay = PriceOverlay()
    overlay.show_status(QRect(0, 0, 400, 300), QRect(100, 120, 200, 150), scanning_status())

    assert overlay._status_timer.isActive()
    assert overlay._status_anchor == QRect(100, 120, 200, 150)

    overlay.hide()

    assert not overlay._status_timer.isActive()
    assert overlay._status is None
    overlay.close()


def test_detected_rows_are_mapped_from_the_crop_onto_the_client_rectangle():
    rects = detected_row_rects(
        (_Band(0, 100), _Band(120, 260), _Band(50, 50)),
        prepared_width=400,
        prepared_height=300,
        panel_width=360,
        capture_rect=QRect(300, 200, 200, 150),
        client_rect=QRect(100, 50, 800, 600),
    )

    assert rects == (QRect(200, 150, 180, 50), QRect(200, 210, 180, 70)), (
        "bands are shifted by the crop origin and scaled by the crop size"
    )


def test_detected_rows_survive_a_frame_that_measured_nothing():
    assert detected_row_rects(
        (_Band(0, 10),), 0, 0, 100,
        QRect(0, 0, 200, 150), QRect(0, 0, 800, 600),
    ) == ()


def test_the_detected_rows_are_outlined_and_left_hollow(qapp):
    overlay = PriceOverlay()
    overlay.resize(400, 300)
    overlay._status = scanning_status()
    overlay._status_tick = 2
    overlay.set_status_highlights([QRect(50, 100, 200, 60)])

    image = _rendered(overlay)

    edge = image.pixelColor(50, 130)
    assert edge.alpha() > 0
    assert edge.red() > edge.blue(), "the outline is pale gold, never the failure red"
    assert image.pixelColor(150, 130).alpha() == 0, "an outline must not hide the card"
    assert overlay.status_text() == f"{STATUS_SCANNING_TEXT}..", (
        "rows arriving mid-scan must not restart the dots"
    )
    assert STATUS_HIGHLIGHT_PEN_WIDTH == 2
    assert status_highlight_color().alpha() < 255
    overlay.close()


def test_showing_prices_clears_the_detected_row_outlines(qapp):
    overlay = PriceOverlay()
    overlay.resize(400, 300)
    overlay._status = scanning_status()
    overlay.set_status_highlights([QRect(50, 100, 200, 60)])

    overlay.show_prices(QRect(0, 0, 400, 300), 400, 300, 120, [])

    assert overlay._status_highlights == ()
    assert _rendered(overlay).pixelColor(50, 130).alpha() == 0
    overlay.close()


def test_a_status_replaces_whatever_prices_were_on_screen(qapp):
    overlay = PriceOverlay()
    overlay.resize(400, 300)
    overlay._rows = [RewardPriceRow(40, 60, "5.5 ex/each", 5.5)]

    overlay.show_status(QRect(0, 0, 400, 300), None, scanning_status())

    assert overlay._rows == []
    assert overlay.status_plate_geometry().top() == STATUS_PLATE_MARGIN
    overlay.close()


def test_a_row_that_ends_without_a_price_is_marked_in_red_beside_the_panel(qapp):
    overlay = PriceOverlay()
    overlay.resize(420, 120)
    overlay._source_width = 420
    overlay._source_height = 120
    overlay._panel_width = 120
    overlay._rows = [RewardPriceRow(
        40, 60, NO_PRICE_ROW_TEXT, None,
        show_currency_icon=False, status=ROW_STATUS_NO_PRICE,
    )]

    image = _rendered(overlay)

    x = price_label_x(420, 420, 120)
    plate = image.pixelColor(x + 3, 50)
    assert plate.red() > plate.green() and plate.red() > plate.blue()
    metrics = QFontMetrics(overlay._status_font())
    plate_width = (
        metrics.horizontalAdvance(NO_PRICE_ROW_TEXT)
        + PRICE_PLATE_HORIZONTAL_PADDING * 2
    )
    assert image.pixelColor(x + plate_width + 3, 50).alpha() == 0, (
        "no currency icon widens a row that has no price"
    )
    overlay.close()


def test_nothing_is_painted_inside_the_reward_panel_after_a_scan(qapp):
    overlay = PriceOverlay()
    overlay.resize(420, 120)
    overlay._source_width = 420
    overlay._source_height = 120
    overlay._panel_width = 120
    overlay._rows = [
        RewardPriceRow(
            10, 30, UNRECOGNIZED_ROW_TEXT, None,
            show_currency_icon=False, status=ROW_STATUS_UNRECOGNIZED,
        ),
        RewardPriceRow(
            40, 60, NO_PRICE_ROW_TEXT, None,
            show_currency_icon=False, status=ROW_STATUS_NO_PRICE,
        ),
    ]

    image = _rendered(overlay)

    painted = [
        (x, y)
        for y in range(0, 120, 2)
        for x in range(0, 120, 2)
        if image.pixelColor(x, y).alpha() != 0
    ]
    assert painted == [], (
        "our own screen grabs read the overlay back, so the panel area must "
        "stay untouched once the scan is over"
    )
    overlay.close()

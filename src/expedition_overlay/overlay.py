"""Translucent, click-through price overlay drawn over the game client.

One rule governs where anything may be drawn: the tool reads the screen with
its own grabs, and those grabs see the overlay. So nothing that outlives a
scan may be painted inside the reward region - it would come back as a card
edge on the next capture and as a missing card to the panel monitor, which
would then hide the overlay on its own. Everything post-scan therefore lives
to the right of ``panel_right``, exactly where the prices are, and the status
plate sits above or below the region but never over it. The gold row
highlights are the one exception: they only appear after the three captures
are taken and are cleared before the monitor starts.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from PySide6.QtCore import QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QWidget

from .config import DEFAULT_OVERLAY_FONT_SIZE, DEFAULT_OVERLAY_OPACITY
from .controller import MARKER_ROW_STATUSES, RewardPriceRow
from .resources import resource_path

PRICE_PLATE_CORNER_RADIUS = 5
PRICE_PLATE_HORIZONTAL_PADDING = 6
PRICE_PLATE_VERTICAL_PADDING = 3
PRICE_ICON_SIZE = 24
PRICE_ICON_GAP = 5
# QPainter strokes are centered on the glyph path, so width 4 leaves about
# 2 px of outline outside the filled text.
PRICE_TEXT_OUTLINE_PEN_WIDTH = 4
PRICE_TEXT_COLOR = "#FFFFFF"
PRICE_TEXT_HIGHLIGHT_COLOR = "#B0FF7B"
PRICE_FONT_FAMILY = "Segoe UI"

STATUS_KIND_SCANNING = "scanning"
STATUS_KIND_FAILURE = "failure"
StatusKind = Literal["scanning", "failure"]

STATUS_SCANNING_TEXT = "Scanning rewards"
STATUS_FAILURE_PREFIX = "Scan failed: "
STATUS_FAILURE_COLOR = "#8C1818"
STATUS_FAILURE_PLATE_OPACITY = 0.85
# A long OCR or pricing message would otherwise cover the whole panel.
STATUS_FAILURE_MAX_WIDTH_RATIO = 0.6
# The status plate is the only thing on screen, so it ignores a configured
# opacity that would leave it unreadable.
STATUS_PLATE_MIN_OPACITY = 0.6
STATUS_PLATE_GAP = 8
STATUS_PLATE_MARGIN = 12
STATUS_DOTS_INTERVAL_MS = 250
STATUS_DOTS_MAX = 3
# Pale gold: visible over the dark reward panel, and never confused with the
# red that means the scan failed.
STATUS_HIGHLIGHT_COLOR = "#FFE9A8"
STATUS_HIGHLIGHT_OPACITY = 0.7
STATUS_HIGHLIGHT_PEN_WIDTH = 2

# A row that was read but ends without a price wears the failure red on its
# plate, with a thin light border so it reads as a deliberate mark rather than
# a price that happens to be red. The card itself is left untouched: see the
# module docstring.
MARKER_PLATE_BORDER_OPACITY = 0.75
MARKER_PLATE_BORDER_WIDTH = 1


def exalted_icon_path() -> Path:
    """Resolve the Exalted Orb icon drawn on the price plates."""
    return resource_path("assets", "icons", "ExaltedOrb2.png")


def logbook_icon_path() -> Path:
    """Resolve the Expedition Logbook icon that identifies the application.

    This is the application's own face - tray icon, executable and installer -
    while the Exalted Orb above stays reserved for the price plates, where it
    means "this many Exalted Orbs".
    """
    return resource_path("assets", "icons", "ExpeditionLogbook5.png")


def price_label_x(display_width: int, source_width: int, panel_width: int) -> int:
    """Place price text immediately to the right of the detected reward panel."""
    if display_width <= 0 or source_width <= 0:
        return 8
    scaled_panel_right = round(panel_width * display_width / source_width)
    return max(8, min(display_width - 8, scaled_panel_right + 8))


def price_text_color(row: RewardPriceRow) -> QColor:
    return QColor(PRICE_TEXT_HIGHLIGHT_COLOR if row.highlighted else PRICE_TEXT_COLOR)


def price_plate_color(opacity: float) -> QColor:
    """Fade only the plate behind the text, never the text itself.

    Configured opacity therefore controls how much of the game shows through
    without ever costing readability.
    """
    return QColor(0, 0, 0, round(255 * max(0.0, min(1.0, opacity))))


@dataclass(frozen=True)
class OverlayStatus:
    """One line of feedback drawn over the reward region instead of prices.

    A scan takes about a second between the hotkey and the first price, and a
    failure reaches a fullscreen player through nothing else: Windows hides the
    tray balloon while the game holds the screen.
    """

    text: str
    kind: StatusKind = STATUS_KIND_SCANNING


def scanning_status() -> OverlayStatus:
    """The plate shown from the hotkey press until prices or a failure."""
    return OverlayStatus(STATUS_SCANNING_TEXT, STATUS_KIND_SCANNING)


def failure_status(message: str) -> OverlayStatus:
    """The plate that says why a scan produced nothing."""
    return OverlayStatus(f"{STATUS_FAILURE_PREFIX}{message}", STATUS_KIND_FAILURE)


def scanning_text(tick: int, base: str = STATUS_SCANNING_TEXT) -> str:
    """Add nought to three trailing dots, so the plate visibly works."""
    return base + "." * (max(0, tick) % (STATUS_DOTS_MAX + 1))


def status_plate_color(kind: StatusKind, opacity: float) -> QColor:
    """Pick the plate fill: neutral while scanning, dark red when it failed.

    Price plates may fade almost away because their text carries its own
    outline; a status plate stands alone, so it never goes below
    ``STATUS_PLATE_MIN_OPACITY`` whatever the user configured.
    """
    if kind == STATUS_KIND_FAILURE:
        color = QColor(STATUS_FAILURE_COLOR)
        color.setAlpha(round(255 * STATUS_FAILURE_PLATE_OPACITY))
        return color
    return price_plate_color(max(opacity, STATUS_PLATE_MIN_OPACITY))


def is_marker_row(row: RewardPriceRow) -> bool:
    """True for a detected row that ends with a reason instead of a price."""
    return row.status in MARKER_ROW_STATUSES


def marker_plate_border() -> QPen:
    """The thin light border that tells a marker plate from a price plate."""
    color = QColor(PRICE_TEXT_COLOR)
    color.setAlpha(round(255 * MARKER_PLATE_BORDER_OPACITY))
    return QPen(color, MARKER_PLATE_BORDER_WIDTH)


def status_highlight_color() -> QColor:
    """The outline drawn around every reward row the reader found."""
    color = QColor(STATUS_HIGHLIGHT_COLOR)
    color.setAlpha(round(255 * STATUS_HIGHLIGHT_OPACITY))
    return color


def detected_row_rects(
    bands,
    prepared_width: int,
    prepared_height: int,
    panel_width: int,
    capture_rect: QRect,
    client_rect: QRect,
) -> tuple[QRect, ...]:
    """Map OCR row bands from the captured frame onto the client rectangle.

    The reader works on the cropped region at whatever size the grab produced,
    while the overlay draws in client coordinates, so every band is shifted by
    the crop's origin and scaled by the crop's size.
    """
    if prepared_width <= 0 or prepared_height <= 0:
        return ()
    left = capture_rect.x() - client_rect.x()
    top_offset = capture_rect.y() - client_rect.y()
    vertical_scale = capture_rect.height() / prepared_height
    width = min(
        capture_rect.width(),
        round(panel_width * capture_rect.width() / prepared_width),
    )
    if width <= 0:
        return ()
    rects = []
    for band in bands:
        height = round((band.bottom - band.top) * vertical_scale)
        if height <= 0:
            continue
        rects.append(
            QRect(left, round(top_offset + band.top * vertical_scale), width, height),
        )
    return tuple(rects)


def status_plate_rect(
    widget_width: int,
    widget_height: int,
    anchor: QRect | None,
    plate_width: float,
    plate_height: float,
) -> QRectF:
    """Sit the plate just above the reward region, centered on it.

    Above the region keeps the reward cards themselves readable. A region that
    starts at the very top of the client has no room above it, so the plate
    moves just below the region instead - never inside it, because whatever the
    overlay paints over the cards comes back in the next screen grab. Without a
    region at all the plate falls back to the top center of the window.
    """
    if anchor is None or anchor.isEmpty():
        left = (widget_width - plate_width) / 2
        top = float(STATUS_PLATE_MARGIN)
    else:
        left = anchor.center().x() - plate_width / 2
        top = anchor.top() - STATUS_PLATE_GAP - plate_height
        if top < STATUS_PLATE_MARGIN:
            top = anchor.bottom() + STATUS_PLATE_GAP
    left = max(0.0, min(left, widget_width - plate_width))
    top = max(0.0, min(top, widget_height - plate_height))
    return QRectF(left, top, plate_width, plate_height)


class PriceOverlay(QWidget):
    """A frameless, always-on-top widget that never takes input from the game."""

    def __init__(
        self,
        *,
        opacity: float = DEFAULT_OVERLAY_OPACITY,
        font_size: int = DEFAULT_OVERLAY_FONT_SIZE,
    ):
        super().__init__(None)
        self._rows: list[RewardPriceRow] = []
        self._source_width = 1
        self._source_height = 1
        self._panel_width = 0
        self._font_size = font_size
        self._opacity = opacity
        self._plate_color = price_plate_color(opacity)
        self._exalted_icon = QPixmap(str(exalted_icon_path()))
        self._logbook_icon = QPixmap(str(logbook_icon_path()))
        self._status: OverlayStatus | None = None
        self._status_anchor: QRect | None = None
        self._status_highlights: tuple[QRect, ...] = ()
        self._status_tick = 0
        self._status_timer = QTimer(self)
        self._status_timer.setInterval(STATUS_DOTS_INTERVAL_MS)
        self._status_timer.timeout.connect(self._advance_status_dots)
        self.setWindowFlags(
            Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.set_style(opacity=opacity, font_size=font_size)

    def set_style(self, *, opacity: float, font_size: int) -> None:
        self._font_size = font_size
        self._opacity = opacity
        self._plate_color = price_plate_color(opacity)
        self.update()

    # -- status plate ------------------------------------------------------

    def show_status(
        self,
        client_rect: QRect,
        anchor: QRect | None,
        status: OverlayStatus,
    ) -> None:
        """Cover the client rect and draw ``status`` instead of any prices.

        ``anchor`` is the reward region already translated into the client's
        coordinate space; ``None`` means no region is known yet.
        """
        self._rows = []
        self._status = status
        self._status_anchor = QRect(anchor) if anchor is not None else None
        self._status_highlights = ()
        self._status_tick = 0
        if status.kind == STATUS_KIND_SCANNING:
            self._status_timer.start()
        else:
            self._status_timer.stop()
        self.setGeometry(client_rect)
        self.show()
        self.raise_()
        self.update()

    def set_status_highlights(self, rects) -> None:
        """Outline the reward rows the reader found, without restarting the dots.

        The scan is still running when these arrive, so everything else about
        the status plate is left exactly as it is.
        """
        self._status_highlights = tuple(QRect(rect) for rect in rects)
        self.update()

    def clear_status(self) -> None:
        """Drop the status plate and everything that belongs to it."""
        self._status_timer.stop()
        self._status = None
        self._status_anchor = None
        self._status_highlights = ()
        self._status_tick = 0

    def status_text(self) -> str:
        """The text as currently painted, dots included."""
        status = self._status
        if status is None:
            return ""
        if status.kind == STATUS_KIND_SCANNING:
            return scanning_text(self._status_tick, status.text)
        return status.text

    def status_plate_geometry(self) -> QRectF | None:
        """Where the plate lands, so painting and callers share one answer."""
        layout = self._status_layout(QFontMetrics(self._status_font()))
        return None if layout is None else layout[0]

    def _advance_status_dots(self) -> None:
        self._status_tick += 1
        self.update()

    def hideEvent(self, event):
        # A hidden overlay must never keep a timer ticking behind the game.
        self.clear_status()
        super().hideEvent(event)

    # -- prices ------------------------------------------------------------

    def show_prices(
        self,
        client_rect: QRect,
        source_width: int,
        source_height: int,
        panel_width: int,
        rows: list[RewardPriceRow],
    ) -> None:
        """Cover the client rect and draw ``rows`` in its coordinate space."""
        self.clear_status()
        self._source_width = max(1, source_width)
        self._source_height = max(1, source_height)
        self._panel_width = max(0, panel_width)
        self._rows = list(rows)
        self.setGeometry(client_rect)
        self.show()
        self.raise_()
        self.update()

    def _status_font(self) -> QFont:
        font = QFont(PRICE_FONT_FAMILY, self._font_size)
        font.setBold(True)
        return font

    def _status_layout(
        self, metrics: QFontMetrics,
    ) -> tuple[QRectF, str, bool] | None:
        """Measure the plate, its final text and whether an icon fits in it."""
        status = self._status
        if status is None:
            return None
        text = self.status_text()
        has_icon = (
            status.kind == STATUS_KIND_SCANNING and not self._logbook_icon.isNull()
        )
        if status.kind == STATUS_KIND_FAILURE:
            text = metrics.elidedText(
                text,
                Qt.ElideRight,
                round(self.width() * STATUS_FAILURE_MAX_WIDTH_RATIO),
            )
        content_width = metrics.horizontalAdvance(text)
        if has_icon:
            content_width += PRICE_ICON_SIZE + PRICE_ICON_GAP
        content_height = max(PRICE_ICON_SIZE if has_icon else 0, metrics.height())
        plate = status_plate_rect(
            self.width(),
            self.height(),
            self._status_anchor,
            content_width + PRICE_PLATE_HORIZONTAL_PADDING * 2,
            content_height + PRICE_PLATE_VERTICAL_PADDING * 2,
        )
        return plate, text, has_icon

    def _paint_highlights(self, painter: QPainter) -> None:
        painter.setPen(QPen(status_highlight_color(), STATUS_HIGHLIGHT_PEN_WIDTH))
        painter.setBrush(Qt.NoBrush)
        for rect in self._status_highlights:
            painter.drawRoundedRect(
                QRectF(rect), PRICE_PLATE_CORNER_RADIUS, PRICE_PLATE_CORNER_RADIUS,
            )

    def _paint_status(self, painter: QPainter, font: QFont) -> None:
        metrics = painter.fontMetrics()
        layout = self._status_layout(metrics)
        if layout is None:
            return
        # Under the plate: a row outline must never cut through the text.
        self._paint_highlights(painter)
        plate, text, has_icon = layout
        painter.setPen(Qt.NoPen)
        painter.setBrush(status_plate_color(self._status.kind, self._opacity))
        painter.drawRoundedRect(
            plate, PRICE_PLATE_CORNER_RADIUS, PRICE_PLATE_CORNER_RADIUS,
        )

        center_y = plate.center().y()
        text_x = plate.left() + PRICE_PLATE_HORIZONTAL_PADDING
        if has_icon:
            painter.drawPixmap(
                round(text_x), round(center_y - PRICE_ICON_SIZE / 2),
                PRICE_ICON_SIZE, PRICE_ICON_SIZE, self._logbook_icon,
            )
            text_x += PRICE_ICON_SIZE + PRICE_ICON_GAP
        baseline = center_y + (metrics.ascent() - metrics.descent()) / 2
        text_path = QPainterPath()
        text_path.addText(text_x, baseline, font, text)
        painter.setPen(QPen(
            QColor(0, 0, 0, 255), PRICE_TEXT_OUTLINE_PEN_WIDTH,
            Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin,
        ))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(text_path)
        painter.fillPath(text_path, QColor(PRICE_TEXT_COLOR))

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        font = self._status_font()
        painter.setFont(font)
        x = price_label_x(self.width(), self._source_width, self._panel_width)
        scale_y = self.height() / self._source_height
        metrics = painter.fontMetrics()
        for row in self._rows:
            y = round(((row.top + row.bottom) / 2) * scale_y)
            has_icon = row.show_currency_icon and not self._exalted_icon.isNull()
            content_width = metrics.horizontalAdvance(row.text)
            if has_icon:
                content_width += PRICE_ICON_SIZE + PRICE_ICON_GAP
            content_height = max(PRICE_ICON_SIZE if has_icon else 0, metrics.height())
            plate_width = content_width + PRICE_PLATE_HORIZONTAL_PADDING * 2
            plate_height = content_height + PRICE_PLATE_VERTICAL_PADDING * 2
            plate = QRectF(x, y - plate_height / 2, plate_width, plate_height)

            marker = is_marker_row(row)
            # A marker never touches the card: it is the plate itself, in the
            # failure red, out here beside the panel like every price.
            painter.setPen(marker_plate_border() if marker else Qt.NoPen)
            painter.setBrush(
                status_plate_color(STATUS_KIND_FAILURE, self._opacity)
                if marker
                else self._plate_color
            )
            painter.drawRoundedRect(
                plate, PRICE_PLATE_CORNER_RADIUS, PRICE_PLATE_CORNER_RADIUS,
            )

            text_x = x + PRICE_PLATE_HORIZONTAL_PADDING
            if has_icon:
                painter.drawPixmap(
                    round(text_x), y - PRICE_ICON_SIZE // 2,
                    PRICE_ICON_SIZE, PRICE_ICON_SIZE, self._exalted_icon,
                )
                text_x += PRICE_ICON_SIZE + PRICE_ICON_GAP
            baseline = y + (metrics.ascent() - metrics.descent()) / 2
            text_path = QPainterPath()
            text_path.addText(text_x, baseline, font, row.text)
            painter.setPen(QPen(
                QColor(0, 0, 0, 255), PRICE_TEXT_OUTLINE_PEN_WIDTH,
                Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin,
            ))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(text_path)
            painter.fillPath(text_path, price_text_color(row))
        self._paint_status(painter, font)

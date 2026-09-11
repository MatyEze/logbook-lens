"""Translucent, click-through price overlay drawn over the game client."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from .config import DEFAULT_OVERLAY_FONT_SIZE, DEFAULT_OVERLAY_OPACITY
from .controller import RewardPriceRow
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
        self._plate_color = price_plate_color(opacity)
        self._exalted_icon = QPixmap(str(exalted_icon_path()))
        self.setWindowFlags(
            Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.set_style(opacity=opacity, font_size=font_size)

    def set_style(self, *, opacity: float, font_size: int) -> None:
        self._font_size = font_size
        self._plate_color = price_plate_color(opacity)
        self.update()

    def show_prices(
        self,
        client_rect: QRect,
        source_width: int,
        source_height: int,
        panel_width: int,
        rows: list[RewardPriceRow],
    ) -> None:
        """Cover the client rect and draw ``rows`` in its coordinate space."""
        self._source_width = max(1, source_width)
        self._source_height = max(1, source_height)
        self._panel_width = max(0, panel_width)
        self._rows = list(rows)
        self.setGeometry(client_rect)
        self.show()
        self.raise_()
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        font = QFont(PRICE_FONT_FAMILY, self._font_size)
        font.setBold(True)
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

            painter.setPen(Qt.NoPen)
            painter.setBrush(self._plate_color)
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

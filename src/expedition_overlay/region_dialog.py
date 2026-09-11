"""Full-screen drag selector for the reward-panel region."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from .capture import normalized_region_from_selection, path_of_exile_client_rect

SELECTION_COLOR = "#B0FF7B"
DIM_COLOR = QColor(0, 0, 0, 92)
GUIDE_FONT_PIXEL_SIZE = 28
GUIDE_TEXT = (
    "Drag from the top-left to the bottom-right of the reward list.\n"
    "Include the card edges and the empty space below the last card,\n"
    "but not the panel title or its outer frame.\n\n"
    "Enter: confirm     Esc: cancel"
)


class RegionSelector(QDialog):
    """Transparent selector constrained to the Path of Exile client rectangle."""

    def __init__(self, client_rect: QRect, parent=None):
        super().__init__(parent)
        self.client_rect = QRect(client_rect)
        self._origin: QPoint | None = None
        self._selection = QRect()
        guide_font = self.font()
        guide_font.setPixelSize(GUIDE_FONT_PIXEL_SIZE)
        guide_font.setBold(True)
        self.setFont(guide_font)
        self.setWindowTitle("Select the Expedition reward region")
        self.setWindowFlags(
            Qt.Dialog | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setGeometry(client_rect)
        self.setFocusPolicy(Qt.StrongFocus)

    @property
    def selected_region(self) -> dict[str, float] | None:
        selection = QRect(self._selection)
        selection.translate(self.client_rect.topLeft())
        return normalized_region_from_selection(selection, self.client_rect)

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() != Qt.LeftButton:
            return
        self._origin = event.position().toPoint()
        self._selection = QRect(self._origin, QSize())
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent):
        if self._origin is None:
            return
        point = event.position().toPoint()
        point.setX(max(0, min(self.width() - 1, point.x())))
        point.setY(max(0, min(self.height() - 1, point.y())))
        self._selection = QRect(self._origin, point).normalized()
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton:
            self.mouseMoveEvent(event)
            self._origin = None

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if self.selected_region is None:
                QMessageBox.warning(
                    self,
                    "Check the selected region",
                    "The region is too small or reaches outside the game window.",
                )
                return
            self.accept()
            return
        if event.key() == Qt.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setFont(self.font())
        painter.fillRect(self.rect(), DIM_COLOR)
        if not self._selection.isNull():
            painter.setCompositionMode(QPainter.CompositionMode_Clear)
            painter.fillRect(self._selection, Qt.transparent)
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
            painter.setPen(QPen(QColor(SELECTION_COLOR), 3))
            painter.drawRect(self._selection)
        painter.setPen(QColor("white"))
        painter.drawText(
            self.rect().adjusted(20, 20, -20, -20),
            Qt.AlignTop | Qt.AlignHCenter,
            GUIDE_TEXT,
        )


def choose_region(
    parent=None,
    *,
    client_rect_getter=path_of_exile_client_rect,
    selector_class=RegionSelector,
) -> dict[str, float] | None:
    """Run the selector over the live client and return the accepted region."""
    client_rect = client_rect_getter()
    if client_rect is None:
        QMessageBox.warning(
            parent,
            "Path of Exile not found",
            "Start Path of Exile, open the Expedition reward window, then try again.",
        )
        return None
    # The selector covers the client, so any owner window must not sit on top.
    hidden = [
        window for window in (parent,)
        if window is not None and window.isWindow() and window.isVisible()
    ]
    opacities = [window.windowOpacity() for window in hidden]
    for window in hidden:
        window.setWindowOpacity(0.0)
    QApplication.processEvents()
    try:
        selector = selector_class(QRect(client_rect), parent)
        accepted = selector.exec() == QDialog.Accepted
    finally:
        for window, opacity in zip(hidden, opacities):
            window.setWindowOpacity(opacity)
    if not accepted:
        return None
    region = selector.selected_region
    if region is None:
        QMessageBox.warning(
            parent, "Check the selected region", "The selection could not be saved.",
        )
    return region

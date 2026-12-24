"""لوحة رسم فوق إطار فيديو — تلتقط النقرات لتعريف مناطق/نقاط معايرة.

قابلة للاختبار بلا فيديو حقيقي: تُحقن الصورة كـ QImage، والنقر يُحاكى بـ
`add_point_image_coords()`. الإحداثيات تُعاد دائماً بمقياس الصورة الأصلية
(لا بمقياس العرض) حتى تطابق bbox الكشوفات.
"""

from __future__ import annotations

from PyQt6.QtCore import QPoint, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFocusEvent,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import QWidget

from app.ui import theme
from app.utils.geometry import Point

_ARROWS: dict[int, tuple[int, int]] = {
    Qt.Key.Key_Left: (-1, 0),
    Qt.Key.Key_Right: (1, 0),
    Qt.Key.Key_Up: (0, -1),
    Qt.Key.Key_Down: (0, 1),
}


def _is_shift(event: QKeyEvent) -> bool:
    return bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)


class FrameCanvas(QWidget):
    """يعرض إطاراً ويجمع نقاطاً بالنقر (بإحداثيات الصورة الأصلية)."""

    points_changed = pyqtSignal()

    def __init__(self, image: QImage | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._image = image or QImage()
        self._points: list[Point] = []
        # مؤشر لوحة المفاتيح بإحداثيات الصورة — يظهر عند التركيز فقط
        self._cursor: Point | None = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("لوحة رسم النقاط")
        self.setAccessibleDescription(
            "الأسهم تحرّك المؤشر، وShift يحرّكه بكسلاً واحداً، وEnter يضيف نقطة، "
            "وBackspace يتراجع عن آخر نقطة"
        )
        self.setMinimumSize(320, 240)
        self.setMouseTracking(False)

    # ============================================
    # واجهة عامة
    # ============================================
    def set_image(self, image: QImage) -> None:
        self._image = image
        self.update()

    @property
    def has_image(self) -> bool:
        return not self._image.isNull()

    def points(self) -> list[Point]:
        """يعيد النقاط بإحداثيات الصورة الأصلية."""
        return list(self._points)

    def clear_points(self) -> None:
        self._points.clear()
        self.points_changed.emit()
        self.update()

    def undo_point(self) -> None:
        if self._points:
            self._points.pop()
            self.points_changed.emit()
            self.update()

    def add_point_image_coords(self, x: float, y: float) -> None:
        """يُضيف نقطة بإحداثيات الصورة مباشرة (يُستخدم في الاختبارات)."""
        self._points.append((float(x), float(y)))
        self.points_changed.emit()
        self.update()

    # ============================================
    # التحويل بين إحداثيات العرض والصورة
    # ============================================
    def _display_rect(self) -> tuple[float, float, float, float]:
        """يعيد (offset_x, offset_y, scale, _) لصورة مُحجَّمة مع الحفاظ على النسبة."""
        if self._image.isNull():
            return (0.0, 0.0, 1.0, 1.0)
        iw, ih = self._image.width(), self._image.height()
        ww, wh = self.width(), self.height()
        scale = min(ww / iw, wh / ih) if iw and ih else 1.0
        disp_w, disp_h = iw * scale, ih * scale
        off_x = (ww - disp_w) / 2
        off_y = (wh - disp_h) / 2
        return (off_x, off_y, scale, scale)

    def _widget_to_image(self, pos: QPoint) -> Point | None:
        off_x, off_y, scale, _ = self._display_rect()
        if scale <= 0:
            return None
        ix = (pos.x() - off_x) / scale
        iy = (pos.y() - off_y) / scale
        if ix < 0 or iy < 0 or ix > self._image.width() or iy > self._image.height():
            return None
        return (ix, iy)

    # ============================================
    # أحداث
    # ============================================
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._image.isNull() or event.button() != Qt.MouseButton.LeftButton:
            return
        img_pt = self._widget_to_image(event.position().toPoint())
        if img_pt is not None:
            self._points.append(img_pt)
            self.points_changed.emit()
            self.update()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if self._image.isNull():
            super().keyPressEvent(event)
            return
        key = event.key()
        if key in _ARROWS:
            self._move_cursor(*_ARROWS[key], fine=_is_shift(event))
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.add_point_image_coords(*self._cursor_position())
        elif key == Qt.Key.Key_Backspace:
            self.undo_point()
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def _cursor_position(self) -> Point:
        if self._cursor is None:
            self._cursor = (self._image.width() / 2, self._image.height() / 2)
        return self._cursor

    def _move_cursor(self, dx: int, dy: int, *, fine: bool) -> None:
        step = 1.0 if fine else max(1.0, self._image.width() / 100)
        x, y = self._cursor_position()
        self._cursor = (
            min(max(x + dx * step, 0.0), float(self._image.width())),
            min(max(y + dy * step, 0.0), float(self._image.height())),
        )
        self.update()

    def focusInEvent(self, event: QFocusEvent) -> None:  # noqa: N802
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event: QFocusEvent) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self.update()

    def paintEvent(self, _event: object) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(theme.active_palette().canvas_bg))
        if not self._image.isNull():
            off_x, off_y, scale, _ = self._display_rect()
            scaled = QPixmap.fromImage(self._image).scaled(
                int(self._image.width() * scale),
                int(self._image.height() * scale),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            painter.drawPixmap(int(off_x), int(off_y), scaled)
            self._draw_points(painter, off_x, off_y, scale)
            if self.hasFocus():
                self._draw_cursor(painter, off_x, off_y, scale)
        else:
            painter.setPen(QColor(theme.active_palette().plot_fg))
            painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                "تعذّر عرض إطار من المقطع. تأكد أن ملف الفيديو في مكانه وقابل للقراءة.",
            )
        painter.end()

    def _draw_cursor(self, painter: QPainter, off_x: float, off_y: float, scale: float) -> None:
        x, y = self._cursor_position()
        cx, cy = int(off_x + x * scale), int(off_y + y * scale)
        # أبيض بحدّ أسود: يُرى فوق أي صورة، بخلاف لون واحد من الثيم
        for color, width in (("#000000", 5), ("#ffffff", 2)):
            painter.setPen(QPen(QColor(color), width))
            painter.drawLine(cx - 10, cy, cx + 10, cy)
            painter.drawLine(cx, cy - 10, cx, cy + 10)

    def _draw_points(self, painter: QPainter, off_x: float, off_y: float, scale: float) -> None:
        pen = QPen(QColor(theme.active_palette().danger))
        pen.setWidth(2)
        painter.setPen(pen)
        widget_pts = [
            QPoint(int(off_x + px * scale), int(off_y + py * scale)) for px, py in self._points
        ]
        for i, wp in enumerate(widget_pts):
            painter.drawEllipse(wp, 4, 4)
            if i > 0:
                painter.drawLine(widget_pts[i - 1], wp)


__all__ = ["FrameCanvas"]

"""widgets رسوم بيانية بـ PyQtGraph للداشبورد.

كل الألوان من لوحة الثيم. الرسوم للقراءة لا للتحريك: السحب والتكبير معطّلان حتى
تمرّر عجلة الفأرة الصفحة بدل أن تكبّر الرسم.
"""

from __future__ import annotations

from typing import Any

from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QFontMetrics
from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget

from app.ui import theme

# ارتفاع صف الشريط الواحد — يتسع لسطر من اسم المخالفة
_BAR_ROW_HEIGHT = 34
_MIN_CHART_HEIGHT = 220


def _chart_container(title: str, parent: QWidget | None) -> tuple[QWidget, QVBoxLayout]:
    container = QWidget(parent)
    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    label = QLabel(title, container)
    label.setStyleSheet("font-weight: bold;")
    layout.addWidget(label)
    return container, layout


def _add_message(layout: QVBoxLayout, text: str) -> None:
    message = QLabel(text)
    message.setAlignment(Qt.AlignmentFlag.AlignCenter)
    message.setProperty("role", "muted")
    layout.addWidget(message)


def _static_plot(container: QWidget) -> Any:
    """PlotWidget بلون الثيم وبلا سحب ولا قائمة."""
    import pyqtgraph as pg

    palette = theme.active_palette()
    plot = pg.PlotWidget(parent=container)
    plot.setBackground(palette.plot_bg)
    # التطبيق RTL، فيعكس Qt مكان المحاور ويصير `right` على اليسار بعيداً عن الأشرطة
    plot.getPlotItem().setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    plot.setMouseEnabled(x=False, y=False)
    plot.setMenuEnabled(False)
    plot.hideButtons()
    for name in ("bottom", "left", "right"):
        axis = plot.getAxis(name)
        axis.setPen(palette.border)
        axis.setTextPen(palette.plot_fg)
    return plot


def make_bar_chart(
    title: str, data: list[tuple[str, int]], parent: QWidget | None = None
) -> QWidget:
    """أشرطة أفقية تنمو من اليمين، وقيمة كل شريط مكتوبة عند طرفه.

    أفقية لأن أسماء المخالفات العربية طويلة؛ تحت أعمدة رأسية تتراكب بعد ثلاثة.
    """
    container, layout = _chart_container(title, parent)
    if not data:
        _add_message(layout, "لا توجد بيانات")
        return container
    try:
        import pyqtgraph as pg
    except ImportError:
        for label, value in data:
            layout.addWidget(QLabel(f"  • {label}: {value}", container))
        return container

    palette = theme.active_palette()
    plot = _static_plot(container)
    rows = list(range(len(data)))
    values = [value for _, value in data]
    peak = max(values)

    plot.addItem(
        pg.BarGraphItem(x0=0, y=rows, height=0.55, width=values, brush=palette.info, pen=None)
    )
    for row, value in zip(rows, values, strict=True):
        text = pg.TextItem(str(value), color=palette.plot_fg, anchor=(1.2, 0.5))
        text.setPos(value, row)
        plot.addItem(text)

    plot.hideAxis("left")
    plot.hideAxis("bottom")
    plot.showAxis("right")
    axis = plot.getAxis("right")
    axis.setTicks([[(row, label) for row, (label, _) in zip(rows, data, strict=True)]])
    metrics = QFontMetrics(container.font())
    axis.setWidth(max(metrics.horizontalAdvance(label) for label, _ in data) + 24)

    plot.invertX(True)
    plot.invertY(True)
    plot.setXRange(0, peak * 1.12 or 1, padding=0)
    plot.setYRange(-0.6, len(data) - 0.4, padding=0)
    plot.setFixedHeight(len(data) * _BAR_ROW_HEIGHT + 24)
    plot.setAccessibleName(f"{title}: " + "، ".join(f"{label} {value}" for label, value in data))
    layout.addWidget(plot)
    return container


def make_line_chart(
    title: str, points: list[tuple[float, float]], parent: QWidget | None = None
) -> QWidget:
    """خط بنقاط؛ المرور على نقطة يعرض قيمتها."""
    container, layout = _chart_container(title, parent)
    if not points:
        _add_message(layout, "لا توجد بيانات")
        return container
    try:
        import pyqtgraph as pg
    except ImportError:
        for x, y in points:
            layout.addWidget(QLabel(f"  • {x}: {y}", container))
        return container

    palette = theme.active_palette()
    plot = _static_plot(container)
    xs = [x for x, _ in points]
    ys = [y for _, y in points]
    plot.plot(xs, ys, pen=pg.mkPen(palette.info, width=2))
    plot.addItem(
        pg.ScatterPlotItem(
            xs,
            ys,
            size=9,
            brush=palette.info,
            pen=pg.mkPen(palette.plot_bg, width=2),
            hoverable=True,
            hoverSize=13,
            tip=lambda x, y, data: f"{x:g} ← {y:g}",
        )
    )
    plot.showGrid(y=True, alpha=0.15)
    plot.setYRange(0, max(ys) * 1.1 or 1, padding=0)
    plot.getAxis("bottom").setTicks([[(x, f"{x:g}") for x in xs]])
    plot.setMinimumHeight(_MIN_CHART_HEIGHT)
    layout.addWidget(plot)
    return container


def make_heatmap(
    title: str,
    matrix: list[list[int]],
    *,
    row_labels: list[str] | None = None,
    col_labels: list[str] | None = None,
    parent: QWidget | None = None,
) -> QWidget:
    """خريطة حرارية (rows × cols) بلون واحد يشتدّ مع العدد، ومحورين مُسمَّيين."""
    container, layout = _chart_container(title, parent)
    if not matrix or not matrix[0]:
        _add_message(layout, "لا توجد بيانات")
        return container
    try:
        import numpy as np
        import pyqtgraph as pg
    except ImportError:
        _add_message(layout, "pyqtgraph غير متاح")
        return container

    palette = theme.active_palette()
    values = np.array(matrix)
    n_rows, n_cols = values.shape
    peak = int(values.max())
    rows = row_labels or [str(i) for i in range(n_rows)]
    cols = col_labels or [str(i) for i in range(n_cols)]

    plot = _static_plot(container)
    image = pg.ImageItem(values.T, levels=(0, max(peak, 1)))
    image.setLookupTable(
        pg.ColorMap(
            [0.0, 1.0], [pg.mkColor(palette.plot_bg), pg.mkColor(palette.info)]
        ).getLookupTable(nPts=256)
    )
    plot.addItem(image)
    plot.hideAxis("left")
    plot.showAxis("right")
    plot.getAxis("right").setTicks([[(i + 0.5, name) for i, name in enumerate(rows)]])
    plot.getAxis("right").setWidth(
        max(QFontMetrics(container.font()).horizontalAdvance(name) for name in rows) + 24
    )
    plot.getAxis("bottom").setTicks([[(i + 0.5, name) for i, name in enumerate(cols)]])
    plot.invertY(True)
    plot.setXRange(0, n_cols, padding=0)
    plot.setYRange(0, n_rows, padding=0)
    plot.setMinimumHeight(_MIN_CHART_HEIGHT + 20)

    def _show_cell(position: QPointF) -> None:
        point = plot.getViewBox().mapSceneToView(position)
        row, col = int(point.y() // 1), int(point.x() // 1)
        inside = 0 <= row < n_rows and 0 <= col < n_cols
        plot.setToolTip(f"{rows[row]}، {cols[col]}: {values[row, col]}" if inside else "")

    plot.scene().sigMouseMoved.connect(_show_cell)
    layout.addWidget(plot)

    scale = QLabel(f"اللون من 0 إلى {peak} — مرّر المؤشر على خلية لعددها", container)
    scale.setProperty("role", "muted")
    layout.addWidget(scale)
    return container


__all__ = ["make_bar_chart", "make_heatmap", "make_line_chart"]

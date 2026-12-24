"""لوحة رسوم الداشبورد — تقرأ التجميعات من الخدمة وتبني الرسوم."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFrame, QLabel, QScrollArea, QVBoxLayout, QWidget

from app.constants import violation_type_name
from app.core.dashboard import DashboardService
from app.ui.widgets.stats_charts import make_bar_chart, make_heatmap, make_line_chart

ARABIC_WEEKDAYS = ["الإثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]


class ChartsPanel(QScrollArea):
    """الرسوم في عمود واحد قابل للتمرير — كل رسم بعرضه الكامل مهما ضاقت النافذة."""

    def __init__(self, service: DashboardService, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._service = service
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def refresh(self) -> None:
        """يعيد بناء كل الرسوم من القاعدة."""
        content = QWidget(self)
        layout = QVBoxLayout(content)
        layout.setSpacing(16)

        by_type = [(violation_type_name(t), n) for t, n in self._service.violations_by_type()]
        layout.addWidget(make_bar_chart("المخالفات حسب النوع", by_type, content))

        # المخالفات المستثناة من الرسوم الزمنية تُعلَن صراحةً: «لا توجد بيانات»
        # وعند المستخدم مئات المخالفات هو أسوأ مخرَج ممكن.
        excluded = self._service.count_violations_without_time()
        if excluded:
            note = QLabel(
                f"⚠️ {excluded} مخالفة مستثناة من الرسوم الزمنية: مقطعها بلا تاريخ تسجيل. "
                "عيّنه من تبويب المكتبة («تاريخ التسجيل») لتدخل في التحليل الزمني.",
                content,
            )
            note.setWordWrap(True)
            note.setProperty("role", "hint")
            layout.addWidget(note)

        by_hour = dict(self._service.violations_by_hour())
        # الساعات بلا مخالفات صفر حقيقي؛ لو حُذفت لوصل الخط بين طرفيها كأن بينهما بيانات
        hours = [(float(h), float(by_hour.get(h, 0))) for h in range(24)] if by_hour else []
        layout.addWidget(make_line_chart("المخالفات حسب ساعة اليوم", hours, content))

        cells = self._service.violations_heatmap()
        if cells:
            layout.addWidget(
                make_heatmap(
                    "المخالفات حسب اليوم والساعة",
                    [[cells.get((day, h), 0) for h in range(24)] for day in range(7)],
                    row_labels=ARABIC_WEEKDAYS,
                    col_labels=[str(h) for h in range(24)],
                    parent=content,
                )
            )
        layout.addStretch()
        self.setWidget(content)  # يحذف المحتوى السابق


__all__ = ["ARABIC_WEEKDAYS", "ChartsPanel"]

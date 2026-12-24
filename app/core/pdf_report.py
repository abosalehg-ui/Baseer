"""تقرير PDF عربي من اليمين لليسار (reportlab + arabic-reshaper + bidi)."""

from __future__ import annotations

import logging
import os
import re
from html import escape
from pathlib import Path
from typing import Any, Final

from app.config import PROJECT_ROOT
from app.constants import ReviewStatus, review_status_name, violation_type_name
from app.core.dashboard import ViolationRow

logger = logging.getLogger(__name__)

# سنتيمتر بوحدة reportlab (نقطة = 1/72 بوصة). معرَّف هنا حتى يبقى استيراد reportlab
# **كسولاً**: `export_csv` و`export_json` تعملان بلا تثبيته.
CM: Final[float] = 72.0 / 2.54

# سقف صفوف جدول المخالفات في التقرير — يُعرض مع الإجمالي بدل بتر صامت
PDF_VIOLATIONS_LIMIT: Final[int] = 30

_BUNDLED_FONT: Final[str] = "Amiri-Regular.ttf"

# مسارات مرشّحة لخط عربي يدعم التشكيل — أول موجود يُستخدم في PDF
_SYSTEM_ARABIC_FONT_CANDIDATES: tuple[str, ...] = (
    "/usr/share/fonts/truetype/amiri/Amiri-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf",
    "/usr/share/fonts/truetype/kacst/KacstOne.ttf",
    "/Library/Fonts/Arial.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/tahoma.ttf",
)


def find_arabic_font() -> Path | None:
    """يبحث عن ملف خط عربي (TTF) بترتيب: متغيّر بيئة → assets/fonts → خطوط النظام.

    يُرجع أول مسار موجود، أو None (فيعود PDF إلى Helvetica الذي لا يرسم العربية).
    دالة نقية قابلة للاختبار دون reportlab.
    """
    env = os.environ.get("BASEER_PDF_FONT")
    if env and Path(env).is_file():
        return Path(env)

    try:
        from app.config import get_settings

        configured = get_settings().pdf_font
        if configured and Path(configured).is_file():
            return Path(configured)
    except Exception:  # noqa: BLE001
        pass

    assets_fonts = PROJECT_ROOT / "assets" / "fonts"
    if assets_fonts.is_dir():
        # خط التطبيق أولاً: يحوي العربية واللاتينية معاً. خط Noto Naskh المرفق
        # بلا أحرف لاتينية ولا أرقام، فأسماء الملفات والثقة تخرج مربعات فارغة.
        for ttf in (assets_fonts / _BUNDLED_FONT, *sorted(assets_fonts.glob("*.ttf"))):
            if ttf.is_file():
                return ttf

    for candidate in _SYSTEM_ARABIC_FONT_CANDIDATES:
        if Path(candidate).is_file():
            return Path(candidate)
    return None


def _register_arabic_font() -> str | None:
    """يسجّل الخط العربي في reportlab ويُرجع اسمه، أو None لو غير متاح."""
    font_path = find_arabic_font()
    if font_path is None:
        logger.warning(
            "لم يُعثر على خط عربي لـ PDF — النص العربي قد لا يظهر. "
            "ضع خطاً في assets/fonts/ أو عيّن BASEER_PDF_FONT."
        )
        return None
    try:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont

        font_name = "BaseerArabic"
        pdfmetrics.registerFont(TTFont(font_name, str(font_path)))
        logger.info("سُجّل خط PDF العربي: %s", font_path)
        return font_name
    except Exception as exc:  # noqa: BLE001
        logger.warning("تعذّر تسجيل خط PDF العربي %s: %s", font_path, exc)
        return None


def export_pdf(
    study: dict[str, Any],
    violations: list[ViolationRow],
    output_path: Path | str,
    *,
    title: str = "تقرير بَصير — تحليل المخالفات المرورية",
) -> Path:
    """يُصدّر تقرير PDF عربي RTL مع الرسوم الأساسية كجداول."""
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.platypus import SimpleDocTemplate, Spacer
    except ImportError as exc:
        raise RuntimeError("يحتاج reportlab — ثبّت requirements.txt") from exc

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    doc = SimpleDocTemplate(
        str(out),
        pagesize=A4,
        rightMargin=2 * CM,
        leftMargin=2 * CM,
        topMargin=2 * CM,
        bottomMargin=2 * CM,
        title="Baseer Study",
    )

    arabic_font = _register_arabic_font()
    styles = getSampleStyleSheet()
    body_font = arabic_font or styles["Normal"].fontName
    rtl_style = ParagraphStyle(
        "rtl",
        parent=styles["Normal"],
        alignment=2,  # right
        fontName=body_font,
        fontSize=11,
        leading=16,
    )
    title_style = ParagraphStyle(
        "rtl_title",
        parent=styles["Heading1"],
        alignment=2,
        fontName=body_font,
        fontSize=18,
        leading=22,
    )

    width = doc.width
    story: list[Any] = [_paragraph(title, title_style, width), Spacer(1, 12)]

    kpis = study.get("kpis", {})
    story.append(_paragraph("المؤشرات الرئيسية", rtl_style, width))
    story.append(_kpi_table(kpis, arabic_font))
    story.append(Spacer(1, 12))

    story.append(_paragraph("المخالفات حسب النوع", rtl_style, width))
    story.append(_by_type_table(study.get("by_type", []), arabic_font))
    story.append(Spacer(1, 12))

    # التقرير يعرض المخالفات؛ ما رفضه المراجع يبقى في CSV/Excel بحالته
    counted = [v for v in violations if v.review_status != ReviewStatus.FALSE_POSITIVE.value]
    if counted:
        shown = counted[:PDF_VIOLATIONS_LIMIT]
        caption = f"أحدث المخالفات: {len(shown)} من {len(counted)}"
        story.append(_paragraph(caption, rtl_style, width))
        story.append(_violations_table(shown, arabic_font))

    doc.build(story)
    return out


# ============================================
# الجداول
# ============================================
# حشوة الخلية الافتراضية في reportlab (6 نقاط) من كل جهة
_CELL_PADDING: Final[float] = 6.0


def _rtl_table(rows: list[list[str]], widths_cm: list[float], font: str | None) -> object:
    """جدول عمودُه الأول على اليمين. `rows[0]` هو صف العناوين.

    reportlab يرتّب الأعمدة من اليسار دائماً، فنعكسها هنا مرة واحدة.
    """
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Table, TableStyle

    base_font = font or "Helvetica"
    cell = ParagraphStyle("cell", alignment=2, fontName=base_font, fontSize=9, leading=13)
    header = ParagraphStyle("header", parent=cell, fontSize=10, textColor=colors.white)
    widths = [w * CM for w in widths_cm]
    data = [
        [
            _paragraph(text, header if r == 0 else cell, width - 2 * _CELL_PADDING)
            for text, width in zip(row, widths, strict=True)
        ][::-1]
        for r, row in enumerate(rows)
    ]
    table = Table(data, colWidths=widths[::-1], hAlign="RIGHT", repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2c3e50")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), _CELL_PADDING),
                ("RIGHTPADDING", (0, 0), (-1, -1), _CELL_PADDING),
            ]
        )
    )
    return table


def _kpi_table(kpis: dict[str, Any], font: str | None = None) -> object:
    rows = [
        ["المؤشر", "القيمة"],
        ["إجمالي المقاطع", str(kpis.get("total_videos", 0))],
        ["إجمالي المخالفات", str(kpis.get("total_violations", 0))],
        ["متوسط مخالفات/مقطع", f"{kpis.get('avg_violations_per_video', 0.0):.2f}"],
    ]
    excluded = kpis.get("excluded_false_positives", 0)
    if excluded:
        rows.append(["إيجابيات كاذبة مستثناة", str(excluded)])
    return _rtl_table(rows, [8, 4], font)


def _by_type_table(by_type: list[Any], font: str | None = None) -> object:
    rows = [["النوع", "العدد"]]
    rows += [[violation_type_name(vtype), str(count)] for vtype, count in by_type]
    return _rtl_table(rows, [9, 3], font)


def _violations_table(violations: list[ViolationRow], font: str | None = None) -> object:
    rows = [["الملف", "النوع", "الثقة", "الحالة"]]
    rows += [
        [
            v.video_filename,
            v.violation_type_ar,
            f"{v.confidence:.2f}",
            review_status_name(v.review_status),
        ]
        for v in violations
    ]
    return _rtl_table(rows, [6.5, 4, 2, 3.5], font)


# ============================================
# النص
# ============================================
def _paragraph(text: str, style: Any, width: float) -> Any:
    """فقرة عربية ملفوفة داخل `width` نقطة.

    اللفّ يسبق التشكيل: `get_display` يعكس ترتيب الكلمات للعرض، فلو تُرك اللفّ
    لـreportlab لخرج آخر الجملة في السطر الأول. والنص يُهرَّب لأن `Paragraph` يفسّر
    الوسوم، فاسم ملف مثل `a<b>.mp4` يُسقط التصدير كله.
    """
    from reportlab.platypus import Paragraph

    lines = _wrap(text or "—", style.fontName, style.fontSize, width)
    return Paragraph("<br/>".join(escape(_shape(line)) for line in lines), style)


def _wrap(text: str, font: str, size: float, width: float) -> list[str]:
    """يقسم النص المنطقي إلى أسطر يسع كلٌّ منها العرض بعد التشكيل."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    def fits(candidate: str) -> bool:
        return bool(stringWidth(_shape(candidate), font, size) <= width)

    lines: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if fits(candidate):
            current = candidate
            continue
        if current:
            lines.append(current)
        # كلمة أطول من السطر (اسم ملف): نقطعها حرفاً حرفاً
        while len(word) > 1 and not fits(word):
            cut = next(n for n in range(len(word) - 1, 0, -1) if n == 1 or fits(word[:n]))
            lines.append(word[:cut])
            word = word[cut:]
        current = word
    return [*lines, current] if current else lines


_LRM: Final[str] = "\u200e"
_LATIN_RUN = re.compile(r"[A-Za-z0-9][\w.\-]*", re.ASCII)


def _shape(text: str) -> str:
    """يُعيد تشكيل النص العربي للعرض الصحيح في PDF."""
    try:
        from app.utils.arabic_utils import shape_for_pdf

        # علامة LRM قبل كل جزء لاتيني تبقي «3.mp4» متصلاً داخل النص العربي بدل
        # أن يظهر «mp4.3». تُزال بعد الترتيب لأن الخط لا يرسمها.
        return shape_for_pdf(_LATIN_RUN.sub(_LRM + r"\g<0>", text)).replace(_LRM, "")
    except Exception:  # noqa: BLE001
        return text


__all__ = ["export_pdf", "find_arabic_font"]

"""محتوى الدراسة المُصدَّرة: التجهيل، والإيجابيات الكاذبة، ونص PDF."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.anonymizer import anonymize_violation_rows, pseudonymize_plate
from app.core.dashboard import DashboardService, ViolationRow
from app.core.db import Database
from app.core.exporter import build_study, export_excel, export_json, export_pdf
from app.core.pdf_report import _shape, _wrap, find_arabic_font


def _row(**overrides: object) -> ViolationRow:
    values: dict = {
        "id": 1,
        "video_id": 7,
        "video_filename": "home_street.mp4",
        "violation_type": "wrong_direction",
        "violation_type_ar": "السير بالاتجاه المعاكس",
        "start_ms": 0,
        "end_ms": 1000,
        "confidence": 0.87,
        "license_plate": "أ ب ج 1234",
        "review_status": "pending",
        "notes": "سيارة الجار",
        "created_at": None,
        **overrides,
    }
    return ViolationRow(**values)


# ============================================
# التجهيل
# ============================================
def test_anonymised_rows_carry_nothing_identifying() -> None:
    row = anonymize_violation_rows([_row()], salt="k")[0]
    assert row.video_filename == "video_7"
    assert row.notes is None
    assert row.license_plate is not None and row.license_plate.startswith("PLATE-")


def test_same_plate_written_differently_gets_one_code() -> None:
    codes = {
        pseudonymize_plate(p, salt="k")
        for p in ("أ ب ج 1234", "ابج1234", "ا ب ج ١٢٣٤", " أبج  1234 ")
    }
    assert len(codes) == 1


# ============================================
# الإيجابيات الكاذبة
# ============================================
@pytest.fixture()
def reviewed_db(tmp_db: Database) -> Database:
    tmp_db.execute(
        "INSERT INTO videos (filepath, filename, recorded_at) "
        "VALUES ('a', 'secret_place.mp4', TIMESTAMP '2026-03-01 08:30:00')"
    )
    vid = int(tmp_db.fetch_one("SELECT id FROM videos")[0])
    for status in ("pending", "confirmed", "false_positive", None):
        tmp_db.execute(
            "INSERT INTO violations (video_id, violation_type, start_ms, end_ms, confidence, "
            "review_status, notes) VALUES (?, 'speeding', 0, 100, 0.8, ?, 'ملاحظة خاصة')",
            (vid, status),
        )
    return tmp_db


def test_false_positives_leave_every_aggregate(reviewed_db: Database) -> None:
    service = DashboardService(db=reviewed_db)
    kpis = service.get_kpis()
    assert (kpis.total_violations, kpis.excluded_false_positives) == (3, 1)
    assert service.violations_by_type() == [("speeding", 3)]
    assert [n for _, n in service.violations_by_hour()] == [3]
    assert [n for _, n in service.violations_by_weekday()] == [3]
    assert list(service.violations_heatmap().values()) == [3]
    assert [n for _, n in service.violations_over_time()] == [3]
    assert service.violations_by_review_status()["false_positive"] == 1

    reviewed_db.execute("UPDATE videos SET recorded_at = NULL")
    assert service.count_violations_without_time() == 3


def test_exports_state_what_was_excluded(reviewed_db: Database, tmp_path: Path) -> None:
    from openpyxl import load_workbook

    service = DashboardService(db=reviewed_db)
    study = build_study(service, anonymize=True)
    text = export_json(study, tmp_path / "s.json").read_text(encoding="utf-8")
    assert "secret_place" not in text and "ملاحظة خاصة" not in text
    assert len(json.loads(text)["violations"]) == 4  # الحالة تبقى لقياس دقة الكواشف

    rows = anonymize_violation_rows(service.list_violations())
    book = load_workbook(export_excel(study, rows, tmp_path / "s.xlsx"))
    summary = {r[0]: r[1] for r in book["الملخص"].iter_rows(max_col=2, values_only=True)}
    assert summary["إجمالي المخالفات"] == 3
    assert summary["إيجابيات كاذبة مستثناة"] == 1


# ============================================
# PDF
# ============================================
def test_bundled_font_draws_arabic_and_latin(monkeypatch: pytest.MonkeyPatch) -> None:
    """كل حرف نكتبه في التقرير موجود في الخط، وإلا ظهر مربعاً فارغاً."""
    from reportlab.pdfbase.ttfonts import TTFont

    monkeypatch.delenv("BASEER_PDF_FONT", raising=False)
    path = find_arabic_font()
    assert path is not None and path.name == "Amiri-Regular.ttf"
    glyphs = TTFont("probe", str(path)).face.charToGlyph
    text = _shape("إيجابيات كاذبة — السير بالاتجاه المعاكس") + "camera_01-Riyadh.MP4 0.87%/:<>"
    assert [c for c in text if ord(c) not in glyphs] == []


def test_pdf_wraps_logical_text_and_survives_markup(tmp_path: Path) -> None:
    study = {"kpis": {"total_violations": 1}, "by_type": [("speeding", 1)]}
    rows = [
        _row(video_filename="a<b>&_very_long_dashcam_filename_2026_riyadh_ring_road.mp4"),
        _row(video_filename="<para>", review_status="false_positive"),
    ]
    out = export_pdf(study, rows, tmp_path / "r.pdf")
    assert out.stat().st_size > 10_000  # الخط مضمَّن فعلاً

    lines = _wrap("واحد اثنان ثلاثة أربعة خمسة", "Helvetica", 9, 60)
    assert len(lines) > 1
    assert " ".join(lines) == "واحد اثنان ثلاثة أربعة خمسة"
    assert "".join(_wrap("x" * 80, "Helvetica", 9, 60)) == "x" * 80


def test_pdf_keeps_latin_parts_of_arabic_names_in_order() -> None:
    assert "3.mp4" in _shape("كاميرا الدائري 3.mp4")
    assert _shape("VID_2026_6.mp4") == "VID_2026_6.mp4"

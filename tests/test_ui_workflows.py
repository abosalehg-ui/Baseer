"""اختبارات سلوك الواجهة: العمليات الخلفية، التأكيدات، الرسوم، لوحة المفاتيح، الخروج."""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import QEvent, Qt  # noqa: E402
from PyQt6.QtGui import QCloseEvent, QImage, QKeyEvent  # noqa: E402
from PyQt6.QtWidgets import QLabel, QMessageBox  # noqa: E402

from app.core.db import Database  # noqa: E402
from tests.test_ui_views import _pump_until, _seed, isolated_db, qt_app  # noqa: E402, F401


def _add_violation(db: Database, video_id: int, **values: object) -> int:
    row = {
        "video_id": video_id,
        "violation_type": "red_light",
        "start_ms": 1000,
        "end_ms": 2000,
        "confidence": 0.9,
        "review_status": "pending",
        **values,
    }
    marks = ", ".join("?" for _ in row)
    db.execute(
        f"INSERT INTO violations ({', '.join(row)}) VALUES ({marks})",  # noqa: S608
        tuple(row.values()),
    )
    return int(db.fetch_one("SELECT max(id) FROM violations")[0])


def _wait_until_stopped(app, handle) -> None:
    """ينتظر خروج الـthread: تدمير الواجهة وهو يعمل يُسقط العملية (Qt fatal)."""
    assert _pump_until(app, lambda: not handle.is_running())


def _press(widget, key: Qt.Key, modifiers=Qt.KeyboardModifier.NoModifier) -> None:
    widget.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, modifiers))


# ============================================
# العمليات الطويلة خارج الـmain thread
# ============================================
def test_task_worker_reports_result_and_failure(qt_app) -> None:  # noqa: F811
    from app.workers.task_worker import TaskWorker

    results: list[object] = []
    errors: list[str] = []

    def _boom() -> None:
        raise ValueError("سبب واضح")

    for task in (lambda: 7, _boom):
        worker = TaskWorker(task)
        worker.finished.connect(results.append)
        worker.failed.connect(errors.append)
        worker.run()

    assert results == [7]
    assert errors == ["سبب واضح"]


def test_evaluation_runs_off_main_thread(
    qt_app, isolated_db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    from app.core.trainer import EvalReport
    from app.ui.trainer_view import TrainerView

    view = TrainerView()
    best = tmp_path / "finetuned" / view._run_name.text() / "weights" / "best.pt"
    best.parent.mkdir(parents=True)
    best.write_text("x", encoding="utf-8")
    view._settings = SimpleNamespace(models_dir=tmp_path)
    threads: list[threading.Thread] = []

    def _evaluate(*_args: object, **_kwargs: object) -> EvalReport:
        threads.append(threading.current_thread())
        raise RuntimeError("توقّف هنا")

    messages: list[str] = []
    monkeypatch.setattr(view._service, "evaluate", _evaluate)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: messages.append(args[-1]))

    view._on_evaluate()
    (handle,) = view.background_handles()
    assert not view._eval_btn.isEnabled()

    assert _pump_until(qt_app, lambda: bool(messages))
    assert messages == ["توقّف هنا"]
    assert threads and threads[0] is not threading.main_thread()
    assert view._eval_btn.isEnabled()
    assert view.background_handles() == []
    _wait_until_stopped(qt_app, handle)


def test_cvat_export_runs_off_main_thread(
    qt_app, isolated_db: Database, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    from app.ui.annotator_view import AnnotatorView

    view = AnnotatorView()
    release = threading.Event()
    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda *args: shown.append(args[-1]))

    def _export() -> list[Path]:
        release.wait(5)
        return [Path("a.xml"), Path("b.xml")]

    view._start_task(_export, "جارٍ...", view._on_cvat_exported)
    (handle,) = view.background_handles()
    assert not view._export_btn.isEnabled() and not view._prepare_btn.isEnabled()

    release.set()
    assert _pump_until(qt_app, lambda: bool(shown))
    assert "2" in shown[0]
    assert view._export_btn.isEnabled() and view._prepare_btn.isEnabled()
    _wait_until_stopped(qt_app, handle)


def test_inference_progress_follows_frames(qt_app, isolated_db: Database) -> None:  # noqa: F811
    from app.ui.annotator_view import AnnotatorView

    view = AnnotatorView()
    view._on_inference_progress(1, 2, 5)
    assert view._progress.maximum() == 0  # عدد الإطارات غير معروف بعد
    view._on_frame_progress(30, 120)
    assert (view._progress.value(), view._progress.maximum()) == (30, 120)


# ============================================
# الاستخراج
# ============================================
def test_reextraction_asks_only_when_it_replaces(
    qt_app,  # noqa: F811
    isolated_db: Database,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.ui.analysis_view import AnalysisView

    video_id = _seed(isolated_db, tmp_path)
    view = AnalysisView()
    asked: list[str] = []

    def _refuse(*args: object) -> QMessageBox.StandardButton:
        asked.append(str(args[2]))
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", _refuse)

    assert view._confirm_replacing([video_id])
    _add_violation(isolated_db, video_id, review_status="confirmed")
    assert view._confirm_replacing([video_id])
    assert asked == []

    _add_violation(isolated_db, video_id)
    assert not view._confirm_replacing([video_id])
    assert "1 مخالفة تلقائية" in asked[0]


# ============================================
# الداشبورد
# ============================================
def test_dashboard_charts_build_when_visible_and_follow_reviews(
    qt_app,  # noqa: F811
    isolated_db: Database,  # noqa: F811
    tmp_path: Path,
) -> None:
    from app.ui.dashboard_view import DashboardView

    video_id = _seed(isolated_db, tmp_path)
    violation = _add_violation(isolated_db, video_id)
    view = DashboardView()
    view.refresh()
    assert not view._charts_stale

    view._sections.setCurrentIndex(1)
    view._mark_review(violation, "false_positive")
    assert view._charts_stale
    titles = [label.text() for label in view.findChildren(QLabel)]
    assert "إجمالي المخالفات (عدا 1 كاذبة)" in titles

    view._sections.setCurrentIndex(0)
    assert not view._charts_stale


def test_heatmap_and_bars_render_with_arabic_labels(qt_app) -> None:  # noqa: F811
    pytest.importorskip("pyqtgraph")
    import pyqtgraph as pg

    from app.ui.widgets.charts_panel import ARABIC_WEEKDAYS
    from app.ui.widgets.stats_charts import make_bar_chart, make_heatmap, make_line_chart

    bars = make_bar_chart("نوع", [("قطع الإشارة الحمراء", 4), ("السرعة الزائدة", 0)])
    axis = bars.findChild(pg.PlotWidget).getAxis("right")
    assert [text for _, text in axis._tickLevels[0]] == ["قطع الإشارة الحمراء", "السرعة الزائدة"]

    heat = make_heatmap(
        "حرارية", [[0] * 24 for _ in range(7)], row_labels=ARABIC_WEEKDAYS, col_labels=None
    )
    days = heat.findChild(pg.PlotWidget).getAxis("right")._tickLevels[0]
    assert [text for _, text in days] == ARABIC_WEEKDAYS

    for empty in (make_bar_chart("ف", []), make_line_chart("ف", []), make_heatmap("ف", [])):
        assert any(label.text() == "لا توجد بيانات" for label in empty.findChildren(QLabel))


# ============================================
# لوحة الرسم بلوحة المفاتيح
# ============================================
def test_frame_canvas_is_usable_from_keyboard(qt_app) -> None:  # noqa: F811
    from app.ui.widgets.frame_canvas import FrameCanvas

    image = QImage(200, 100, QImage.Format.Format_RGB32)
    image.fill(0)
    canvas = FrameCanvas(image)
    assert canvas.focusPolicy() == Qt.FocusPolicy.StrongFocus

    _press(canvas, Qt.Key.Key_Right)
    _press(canvas, Qt.Key.Key_Return)
    _press(canvas, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
    _press(canvas, Qt.Key.Key_Return)
    assert canvas.points() == [(102.0, 50.0), (102.0, 51.0)]

    _press(canvas, Qt.Key.Key_Backspace)
    assert len(canvas.points()) == 1
    for _ in range(200):
        _press(canvas, Qt.Key.Key_Left)
    assert canvas._cursor_position()[0] == 0.0


def test_zone_editor_explains_direction_zone(
    qt_app, isolated_db: Database, tmp_path: Path  # noqa: F811
) -> None:
    from app.ui.dialogs.zone_editor_dialog import ZoneEditorDialog

    image = QImage(200, 100, QImage.Format.Format_RGB32)
    dialog = ZoneEditorDialog(video_id=_seed(isolated_db, tmp_path), db=isolated_db, image=image)
    dialog._type_combo.setCurrentIndex(dialog._type_combo.findData("lane_direction"))
    assert dialog._type_combo.currentText() == "اتجاه السير"
    assert "أول نقطتين" in dialog._type_hint.text()


# ============================================
# الخروج وعمليات جارية
# ============================================
class _StuckHandle:
    """عامل لا يستجيب للإلغاء خلال المهلة."""

    def is_running(self) -> bool:
        return True

    def cancel(self) -> None: ...

    def wait(self, *_args: object) -> bool:
        return False


@pytest.mark.parametrize("leave", [False, True])
def test_close_with_unfinished_work_asks(
    qt_app,  # noqa: F811
    isolated_db: Database,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    leave: bool,
) -> None:
    from app.ui import main_window as module

    window = module.MainWindow()
    forced: list[bool] = []
    answer = QMessageBox.StandardButton.Yes if leave else QMessageBox.StandardButton.No
    monkeypatch.setattr(window, "background_handles", lambda: [_StuckHandle()])
    monkeypatch.setattr(module, "cancel_and_wait", lambda handles: len(handles))
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: answer)
    monkeypatch.setattr(window, "_force_exit", lambda: forced.append(True))

    event = QCloseEvent()
    window.closeEvent(event)

    assert forced == ([True] if leave else [])
    if not leave:
        assert not event.isAccepted()
        assert isolated_db.fetch_one("SELECT 1") == (1,)  # القاعدة ما زالت مفتوحة


# ============================================
# عرض النصوص
# ============================================
def test_isolate_is_reversible_and_keeps_text() -> None:
    from app.ui.display import isolate

    shown = isolate("كاميرا 3.mp4")
    assert "\u20663.mp4\u2069" in shown
    assert "".join(c for c in shown if not 0x2066 <= ord(c) <= 0x2069) == "كاميرا 3.mp4"
    assert isolate("VID_1.mp4") == "\u2068VID_1.mp4\u2069"
    assert isolate("") == ""


def test_dialogs_escape_file_names(qt_app) -> None:  # noqa: F811
    from app.ui.dialogs.recorded_at_dialog import RecordedAtDialog

    dialog = RecordedAtDialog(filename="<img src=x>.mp4")
    texts = [label.text() for label in dialog.findChildren(QLabel)]
    assert any("&lt;img src=x&gt;.mp4" in text for text in texts)

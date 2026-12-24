"""واجهة التدريب — اختيار النموذج/الـ dataset، تشغيل، عرض logs والمقاييس."""

from __future__ import annotations

import logging
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.config import get_settings
from app.core.trainer import (
    EpochMetrics,
    EvalReport,
    TrainConfig,
    TrainerService,
    TrainResult,
)
from app.workers.runner import ThreadHandle, run_worker
from app.workers.task_worker import TaskWorker
from app.workers.training_worker import TrainingWorker

logger = logging.getLogger(__name__)


class TrainerView(QWidget):
    """تبويب التدريب."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = get_settings()
        self._service = TrainerService()
        self._training: ThreadHandle | None = None
        self._evaluation: ThreadHandle | None = None
        self._build_ui()

    def background_handles(self) -> list[ThreadHandle]:
        """مقابض العمّال الجارية — يقرأها `MainWindow.closeEvent` قبل إغلاق القاعدة."""
        return [h for h in (self._training, self._evaluation) if h is not None]

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        root.addLayout(self._build_paths_row())
        root.addLayout(self._build_hyperparams())
        root.addLayout(self._build_actions())

        self._progress = QProgressBar(self)
        self._progress.setVisible(False)
        root.addWidget(self._progress)

        self._status = QLabel("جاهز", self)
        root.addWidget(self._status)

        # logs + جدول تقييم
        self._log = QTextEdit(self)
        self._log.setReadOnly(True)
        self._log.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        root.addWidget(self._log, stretch=2)

        self._eval_table = QTableWidget(0, 2, self)
        self._eval_table.setHorizontalHeaderLabels(["الفئة", "mAP50"])
        self._eval_table.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self._eval_table.setAlternatingRowColors(True)
        self._eval_table.setAccessibleName("جدول تقييم النموذج لكل فئة")
        eval_header = self._eval_table.horizontalHeader()
        if eval_header is not None:
            eval_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            eval_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self._eval_table, stretch=1)

    def _build_paths_row(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        bar.addWidget(QLabel("النموذج الأساسي:", self))
        self._model_label = QLabel(self._default_base_model(), self)
        bar.addWidget(self._model_label, stretch=1)
        model_btn = QPushButton("اختر...", self)
        model_btn.clicked.connect(self._on_pick_model)
        bar.addWidget(model_btn)

        bar.addSpacing(20)
        bar.addWidget(QLabel("dataset.yaml:", self))
        self._ds_label = QLabel(self._default_dataset_yaml(), self)
        bar.addWidget(self._ds_label, stretch=1)
        ds_btn = QPushButton("اختر...", self)
        ds_btn.clicked.connect(self._on_pick_dataset)
        bar.addWidget(ds_btn)
        return bar

    def _build_hyperparams(self) -> QFormLayout:
        form = QFormLayout()
        self._epochs = QSpinBox(self)
        self._epochs.setRange(1, 1000)
        self._epochs.setValue(100)
        form.addRow("Epochs:", self._epochs)

        self._batch = QSpinBox(self)
        self._batch.setRange(1, 256)
        self._batch.setValue(16)
        form.addRow("Batch:", self._batch)

        self._imgsz = QSpinBox(self)
        self._imgsz.setRange(320, 1280)
        self._imgsz.setSingleStep(32)
        self._imgsz.setValue(640)
        form.addRow("Image size:", self._imgsz)

        self._patience = QSpinBox(self)
        self._patience.setRange(0, 200)
        self._patience.setValue(20)
        form.addRow("Patience:", self._patience)

        self._lr0 = QDoubleSpinBox(self)
        self._lr0.setDecimals(5)
        self._lr0.setRange(1e-5, 1.0)
        self._lr0.setSingleStep(0.0005)
        self._lr0.setValue(0.001)
        form.addRow("Initial LR:", self._lr0)

        self._run_name = QLineEdit(self._next_run_name(), self)
        form.addRow("Run name:", self._run_name)
        return form

    def _build_actions(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        self._start_btn = QPushButton("بدء التدريب", self)
        self._start_btn.clicked.connect(self._on_start)
        bar.addWidget(self._start_btn)

        self._stop_btn = QPushButton("إيقاف التدريب", self)
        self._stop_btn.setAccessibleName("إيقاف التدريب بعد الـ epoch الحالي")
        self._stop_btn.setEnabled(False)
        self._stop_btn.clicked.connect(self._on_stop)
        bar.addWidget(self._stop_btn)

        self._eval_btn = QPushButton("تقييم best.pt", self)
        self._eval_btn.clicked.connect(self._on_evaluate)
        bar.addWidget(self._eval_btn)

        clear_btn = QPushButton("مسح السجل", self)
        clear_btn.clicked.connect(lambda: self._log.clear())
        bar.addWidget(clear_btn)
        bar.addStretch()
        return bar

    # ============================================
    # أفعال
    # ============================================
    def _on_pick_model(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "اختر النموذج الأساسي", str(self._settings.models_dir), "PyTorch (*.pt)"
        )
        if path:
            self._model_label.setText(path)

    def _on_pick_dataset(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "اختر dataset.yaml", str(self._settings.data_dir), "YAML (*.yaml *.yml)"
        )
        if path:
            self._ds_label.setText(path)

    def _on_start(self) -> None:
        if self._training is not None and self._training.is_running():
            QMessageBox.information(self, "التدريب يعمل", "هناك تدريب جارٍ.")
            return

        base = Path(self._model_label.text())
        ds = Path(self._ds_label.text())
        if not base.exists():
            QMessageBox.warning(self, "النموذج مفقود", f"غير موجود: {base}")
            return
        if not ds.exists():
            QMessageBox.warning(self, "dataset.yaml مفقود", f"غير موجود: {ds}")
            return

        config = TrainConfig(
            base_model=base,
            dataset_yaml=ds,
            epochs=int(self._epochs.value()),
            batch=int(self._batch.value()),
            imgsz=int(self._imgsz.value()),
            patience=int(self._patience.value()),
            lr0=float(self._lr0.value()),
            device=self._settings.cuda_device,
            project=self._settings.models_dir / "finetuned",
            name=self._run_name.text(),
        )
        self._start_training(config)

    def _start_training(self, config: TrainConfig) -> None:
        self._progress.setVisible(True)
        self._progress.setRange(0, config.epochs)
        self._progress.setValue(0)
        self._status.setText(f"بدء التدريب — {config.epochs} epoch")
        self._log.append(f"=== بدء تدريب {config.name} ===")
        self._log.append(f"base: {config.base_model}")
        self._log.append(f"data: {config.dataset_yaml}")

        # نفس نمط بقية العمّال (`run_worker`): ربط ستّ إشارات يدوياً في كل view
        # هو ما يضيّع `deleteLater` أو مرجع الـthread فتظهر انهيارات عشوائية.
        self._training = run_worker(
            TrainingWorker(config, service=self._service),
            parent=self,
            on_finished=self._on_finished,
            on_failed=self._on_failed,
            signal_bindings={"epoch_done": self._on_epoch},
        )
        self._start_btn.setEnabled(False)
        self._stop_btn.setEnabled(True)

    def _on_stop(self) -> None:
        if self._training is not None and self._training.cancel():
            self._status.setText("جارٍ الإيقاف بعد الـ epoch الحالي...")
            self._log.append("⏹ طُلب إيقاف التدريب")
            self._stop_btn.setEnabled(False)

    def _on_epoch(self, m: EpochMetrics) -> None:
        self._progress.setValue(m.epoch)
        map_str = f"mAP50={m.map50:.3f}" if m.map50 is not None else "—"
        self._log.append(
            f"[epoch {m.epoch}/{m.total}] "
            f"box={m.box_loss:.4f} cls={m.cls_loss:.4f} dfl={m.dfl_loss:.4f} {map_str}"
        )
        self._status.setText(f"epoch {m.epoch}/{m.total}")

    def _on_finished(self, result: TrainResult) -> None:
        self._progress.setVisible(False)
        self._status.setText(f"اكتمل — {result.run_dir}")
        self._log.append("=== انتهى التدريب ===")
        self._log.append(f"best.pt: {result.best_pt}")
        if result.final_map50 is not None:
            self._log.append(f"mAP50 النهائية: {result.final_map50:.3f}")
        self._training = None
        self._start_btn.setEnabled(True)
        self._stop_btn.setEnabled(False)

    def _on_failed(self, message: str) -> None:
        self._progress.setVisible(False)
        self._status.setText("فشل التدريب")
        self._log.append(f"✗ خطأ: {message}")
        self._start_btn.setEnabled(True)
        self._stop_btn.setEnabled(False)
        QMessageBox.critical(self, "فشل التدريب", message)
        self._training = None

    def _on_evaluate(self) -> None:
        best = (
            self._settings.models_dir / "finetuned" / self._run_name.text() / "weights" / "best.pt"
        )
        ds = Path(self._ds_label.text())
        if not best.exists():
            QMessageBox.warning(self, "best.pt مفقود", f"غير موجود: {best}")
            return
        self._eval_btn.setEnabled(False)
        self._status.setText("جارٍ تقييم best.pt...")
        self._evaluation = run_worker(
            TaskWorker(lambda: self._service.evaluate(best, ds)),
            parent=self,
            on_finished=self._show_eval_report,
            on_failed=self._on_evaluate_failed,
        )

    def _end_evaluation(self, status: str) -> None:
        self._evaluation = None
        self._eval_btn.setEnabled(True)
        self._status.setText(status)

    def _on_evaluate_failed(self, message: str) -> None:
        self._end_evaluation("فشل التقييم")
        QMessageBox.critical(self, "فشل التقييم", message)

    def _show_eval_report(self, report: EvalReport) -> None:
        self._end_evaluation(f"اكتمل التقييم — mAP50={report.map50:.3f}")
        self._log.append(
            f"=== التقييم: mAP50={report.map50:.3f} mAP={report.map:.3f} "
            f"P={report.precision:.3f} R={report.recall:.3f} ==="
        )
        items = list(report.per_class_map50.items())
        self._eval_table.setRowCount(len(items))
        for r, (name, value) in enumerate(items):
            self._eval_table.setItem(r, 0, QTableWidgetItem(str(name)))
            self._eval_table.setItem(r, 1, QTableWidgetItem(f"{value:.3f}"))

    # ============================================
    # مساعدات
    # ============================================
    def _default_base_model(self) -> str:
        return str(self._settings.models_dir / "pretrained" / "yolov8m.pt")

    def _default_dataset_yaml(self) -> str:
        return str(self._settings.data_dir / "dataset" / "dataset.yaml")

    def _next_run_name(self) -> str:
        """يولّد اسم run افتراضياً غير مستخدم (baseer-vN) من مجلدات التدريب السابقة."""
        try:
            existing = {p.name for p in self._service.list_runs()}
        except Exception:  # noqa: BLE001
            existing = set()
        n = 1
        while f"baseer-v{n}" in existing:
            n += 1
        return f"baseer-v{n}"

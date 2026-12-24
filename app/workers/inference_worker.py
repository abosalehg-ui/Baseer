"""عامل خلفي لتشغيل الاستدلال على مجموعة مقاطع."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from PyQt6.QtCore import QObject, pyqtSignal

from app.core.analyzer import (
    AnalysisCancelledError,
    AnalysisConfig,
    AnalysisResult,
    AnalyzerService,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class InferenceReport:
    """ملخّص دفعة استدلال — النتائج **والإخفاقات** معاً.

    الإخفاقات جزء من النتيجة حتى يعرف المستخدم أيّ مقطع فشل ولماذا.
    """

    results: list[AnalysisResult] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    cancelled: bool = False


class InferenceWorker(QObject):
    """يُجري الاستدلال على دفعة مقاطع في thread منفصل."""

    progress = pyqtSignal(int, int, int)  # current, total, video_id
    frame_progress = pyqtSignal(int, int)  # الإطارات المعالجة، الإجمالي (0 = غير معروف)
    finished = pyqtSignal(object)  # InferenceReport
    failed = pyqtSignal(str)

    def __init__(
        self,
        video_ids: list[int],
        config: AnalysisConfig,
        *,
        service: AnalyzerService | None = None,
    ) -> None:
        super().__init__()
        self._video_ids = video_ids
        self._config = config
        self._service = service
        self._cancelled = False
        self._last_percent = -1

    def cancel(self) -> None:
        """يوقف الاستدلال داخل المقطع الجاري، لا بعد انتهائه."""
        self._cancelled = True

    def _on_frame(self, done: int, total: int) -> None:
        # إشارة لكل 1% على الأكثر — لا إشارة لكل إطار
        percent = done * 100 // total if total else done // 100
        if percent != self._last_percent:
            self._last_percent = percent
            self.frame_progress.emit(done, total)

    def run(self) -> None:
        try:
            service = self._service or AnalyzerService()
            results: list[AnalysisResult] = []
            failures: list[str] = []
            for index, vid in enumerate(self._video_ids, start=1):
                if self._cancelled:
                    break
                self._last_percent = -1
                self.progress.emit(index, len(self._video_ids), vid)
                try:
                    results.append(
                        service.analyze_video(
                            vid,
                            self._config,
                            should_stop=lambda: self._cancelled,
                            progress_cb=self._on_frame,
                        )
                    )
                except AnalysisCancelledError:
                    break
                except Exception as exc:  # noqa: BLE001
                    logger.exception("فشل تحليل المقطع %d: %s", vid, exc)
                    failures.append(f"المقطع #{vid}: {exc}")
            self.finished.emit(
                InferenceReport(results=results, failures=failures, cancelled=self._cancelled)
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("فشل عامل الاستدلال")
            self.failed.emit(str(exc))


__all__ = ["InferenceReport", "InferenceWorker"]

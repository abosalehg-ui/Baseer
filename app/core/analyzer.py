"""خدمة التحليل — inference عبر YOLO وتخزين الكشوفات في DB."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from app.config import AppSettings, get_settings
from app.constants import ReviewStatus, VideoStatus
from app.core.db import Database, get_database
from app.core.inference import (
    AnalysisCancelledError,
    AnalysisConfig,
    Detection,
    InferenceRun,
    collect_detections,
    run_yolo,
)
from app.core.readiness import (
    VideoReadiness,
    model_classes_for,
    readiness_bulk,
    readiness_for,
)

logger = logging.getLogger(__name__)


@dataclass
class AnalysisResult:
    """ملخّص ناتج تحليل مقطع واحد."""

    video_id: int
    total_frames: int
    detections_count: int


# نوع الـ callable الذي يُجري الاستدلال الفعلي على ملف فيديو
# نأخذه كـ dependency لتسهيل الـ mocking في الاختبارات.
InferenceCallable = Callable[[Path, AnalysisConfig], Iterable[Detection]]

# مخالفة تلقائية لم يحكم عليها إنسان بعد — وحدها القابلة للاستبدال
_UNREVIEWED_AUTO = (
    f"(source = 'auto' AND COALESCE(review_status, '{ReviewStatus.PENDING.value}') "
    f"= '{ReviewStatus.PENDING.value}')"
)


def _already_reviewed(candidate: Any, reviewed: Iterable[tuple[str, int | None, int, int]]) -> bool:
    """هل حكم مراجع على هذه المخالفة نفسها من قبل؟

    نفس النوع في زمن متداخل ولنفس المركبة. لو غاب رقم المركبة من أحد الطرفين
    نكتفي بالنوع والزمن.
    """
    return any(
        candidate.violation_type.value == vtype
        and candidate.start_ms <= end
        and start <= candidate.end_ms
        and (track is None or candidate.track_id is None or track == candidate.track_id)
        for vtype, track, start, end in reviewed
    )


class AnalyzerService:
    """خدمة استدلال على المقاطع وتخزين الكشوفات."""

    def __init__(
        self,
        *,
        db: Database | None = None,
        settings: AppSettings | None = None,
        inference_fn: InferenceCallable | None = None,
        ocr_service: Any = None,
        frame_provider_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._db = db or get_database(self._settings)
        self._inference_fn = inference_fn
        # اختياريان لقراءة اللوحات — قابلان للحقن للاختبار. عند None يُبنيان كسولاً
        # عند الحاجة فقط (وجود كشوفات license_plate + ملف فيديو).
        self._ocr_service = ocr_service
        self._frame_provider_factory = frame_provider_factory
        self._last_detector_failures: list[str] = []

    # ============================================
    # واجهة عامة
    # ============================================
    def analyze_video(
        self,
        video_id: int,
        config: AnalysisConfig,
        *,
        should_stop: Callable[[], bool] | None = None,
        progress_cb: Callable[[int, int], None] | None = None,
    ) -> AnalysisResult:
        """يُجري الاستدلال على مقطع ويخزّن الكشوفات في DB.

        Raises:
            AnalysisCancelledError: لو أعادت `should_stop` True أثناء العمل. كشوفات
                المقطع السابقة تبقى كما هي — لا نخزّن نتيجة نصف مقطع.
        """
        video_row = self._db.fetch_one("SELECT id, filepath FROM videos WHERE id = ?", (video_id,))
        if video_row is None:
            raise ValueError(f"لا يوجد مقطع بالمعرّف {video_id}")
        filepath = Path(str(video_row[1]))
        if not filepath.exists():
            raise FileNotFoundError(f"الملف غير موجود: {filepath}")

        run = InferenceRun(should_stop=should_stop, progress_cb=progress_cb)
        source = (
            self._inference_fn(filepath, config)
            if self._inference_fn is not None
            else run_yolo(filepath, config, run)
        )
        detections = collect_detections(source, run)
        # التخزين يضبط الحالة داخل المعاملة نفسها — لا تحديث منفصل بعدها
        self._store_detections(video_id, detections, config, run.model_classes)

        frames = len({d.frame_no for d in detections})
        logger.info(
            "تم تحليل المقطع %s: %d كشف عبر %d فريم", filepath.name, len(detections), frames
        )
        return AnalysisResult(
            video_id=video_id, total_frames=frames, detections_count=len(detections)
        )

    def analyze_batch(
        self,
        video_ids: list[int],
        config: AnalysisConfig,
        *,
        progress_cb: Callable[[int, int, int], None] | None = None,
    ) -> list[AnalysisResult]:
        """يحلّل دفعة من المقاطع."""
        results: list[AnalysisResult] = []
        for index, vid in enumerate(video_ids, start=1):
            if progress_cb is not None:
                progress_cb(index, len(video_ids), vid)
            try:
                results.append(self.analyze_video(vid, config))
            except Exception:  # noqa: BLE001
                # المقطع الفاشل لا يُسقط الدفعة؛ السبب في السجل، والعامل
                # (`workers/inference_worker.py`) يجمع الإخفاقات ويعرضها للمستخدم.
                logger.exception("فشل تحليل المقطع %d", vid)
        return results

    def list_unanalyzed_video_ids(self) -> list[int]:
        """يعيد معرفات المقاطع التي لم تُحلَّل بعد."""
        rows = self._db.fetch_all(
            "SELECT id FROM videos WHERE status = ? ORDER BY id",
            (VideoStatus.IMPORTED.value,),
        )
        return [int(r[0]) for r in rows]

    def detections_for_video(self, video_id: int) -> list[Detection]:
        """يعيد كل الكشوفات المخزَّنة لمقطع."""
        rows = self._db.fetch_all(
            "SELECT frame_no, timestamp_ms, class_name, confidence, "
            "bbox_x1, bbox_y1, bbox_x2, bbox_y2, track_id "
            "FROM detections WHERE video_id = ? ORDER BY frame_no, id",
            (video_id,),
        )
        return [
            Detection(
                frame_no=int(r[0]),
                timestamp_ms=int(r[1]),
                class_name=str(r[2]),
                confidence=float(r[3]),
                bbox=(float(r[4]), float(r[5]), float(r[6]), float(r[7])),
                track_id=int(r[8]) if r[8] is not None else None,
            )
            for r in rows
        ]

    def extract_violations(self, video_id: int, *, fps: float | None = None) -> int:
        """يُشغّل محرك القواعد على كشوفات مقطع ويخزّن المخالفات في DB.

        يستدعي بعد `analyze_video()` لتوليد جدول `violations` للمقطع.
        يُرجع عدد المخالفات المخزَّنة.

        ما راجعه إنسان لا يُمسّ: تُستبدَل المخالفات التلقائية التي ما زالت
        `pending` وحدها، ولا يُعاد إدراج مخالفة سبق الحكم عليها.
        """
        from app.core.calibration import CalibrationService
        from app.core.detectors import FollowingDistanceDetector, HighBeamDetector
        from app.core.rules import (
            SpeedingDetector,
            all_default_detectors,
            load_zones_from_db,
            run_detectors,
        )

        detections = self.detections_for_video(video_id)
        if not detections:
            return 0
        actual_fps = fps if fps is not None else self._fps_for_video(video_id)
        zones = load_zones_from_db(video_id, self._db)

        # نُضيف الكواشف التي تحتاج معايرة أو ملف فيديو فقط عند توفرها
        detectors = all_default_detectors()
        calibration = CalibrationService(db=self._db).get_calibration(video_id)
        if calibration is not None and calibration.meters_per_px > 0:
            # كلا الكاشفين يحتاجان المعايرة نفسها (meters_per_px)
            detectors.append(SpeedingDetector(meters_per_px=calibration.meters_per_px))
            detectors.append(FollowingDistanceDetector(meters_per_px=calibration.meters_per_px))
        video_filepath = self._video_filepath(video_id)
        if video_filepath is not None and Path(video_filepath).exists():
            detectors.append(HighBeamDetector(video_path=video_filepath))

        # كاشف يحتاج فئة لا يعرفها النموذج يعطي حكماً بلا معنى (كل راكب «بلا خوذة»)
        model_classes = model_classes_for(self._db, [video_id]).get(video_id)
        if model_classes is not None:
            detectors = [d for d in detectors if d.required_classes <= model_classes]

        run_result = run_detectors(detections, zones, actual_fps, detectors=detectors)
        reviewed = self._reviewed_violations(video_id)
        candidates = [c for c in run_result.candidates if not _already_reviewed(c, reviewed)]
        failures = run_result.failures

        # قراءة لوحات المركبات المخالِفة (اختياري — يُتخطّى بلا كشوفات لوحات/فيديو)
        plates = self._read_plates(candidates, detections, video_filepath)

        rows = [
            (
                video_id,
                c.violation_type.value,
                c.start_ms,
                c.end_ms,
                c.confidence,
                c.track_id,
                json.dumps(c.evidence_frames),
                plates.get(i, (None, None))[0],
                plates.get(i, (None, None))[1],
                c.notes,
                "auto",
            )
            for i, c in enumerate(candidates)
        ]

        # الحذف والإدراج في معاملة واحدة: بدونها، فشل الإدراج يترك المقطع بلا
        # مخالفات تلقائية بعد أن حُذفت القديمة (فقدان بيانات صامت).
        # المخالفات اليدوية وكل ما راجعه إنسان يبقى محفوظاً.
        with self._db.transaction():
            self._db.execute(
                f"DELETE FROM violations WHERE video_id = ? AND {_UNREVIEWED_AUTO}", (video_id,)
            )
            if rows:
                self._db.executemany(
                    """
                    INSERT INTO violations
                        (video_id, violation_type, start_ms, end_ms, confidence,
                         track_id, evidence_frames, license_plate, plate_conf, notes, source)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
            self._db.execute(
                "UPDATE videos SET status = ? WHERE id = ?",
                (VideoStatus.ANALYZED.value, video_id),
            )

        self._db.checkpoint()
        if failures:
            logger.warning(
                "المقطع %d: فشل %d كاشف — %s", video_id, len(failures), "؛ ".join(failures)
            )
        logger.info("تم استخراج %d مخالفة من المقطع %d", len(rows), video_id)
        self._last_detector_failures = failures
        return len(rows)

    def _reviewed_violations(self, video_id: int) -> list[tuple[str, int | None, int, int]]:
        """(النوع، track، البداية، النهاية) لكل مخالفة تلقائية حكم عليها مراجع."""
        rows = self._db.fetch_all(
            "SELECT violation_type, track_id, start_ms, end_ms FROM violations "
            f"WHERE video_id = ? AND source = 'auto' AND NOT ({_UNREVIEWED_AUTO})",
            (video_id,),
        )
        return [
            (str(r[0]), int(r[1]) if r[1] is not None else None, int(r[2] or 0), int(r[3] or 0))
            for r in rows
        ]

    def count_auto_violations(self, video_ids: list[int]) -> tuple[int, int]:
        """(ما سيُستبدَل، ما سيبقى لأنه مُراجَع) لو أُعيد استخراج هذه المقاطع."""
        if not video_ids:
            return 0, 0
        placeholders = ", ".join("?" for _ in video_ids)
        row = self._db.fetch_one(
            f"SELECT COUNT(*) FILTER (WHERE {_UNREVIEWED_AUTO}), COUNT(*) FROM violations "
            f"WHERE source = 'auto' AND video_id IN ({placeholders})",
            tuple(video_ids),
        )
        replaced, total = (int(row[0]), int(row[1])) if row else (0, 0)
        return replaced, total - replaced

    @property
    def last_detector_failures(self) -> list[str]:
        """أسماء/رسائل الكواشف التي فشلت في آخر `extract_violations`.

        تُقرأ من الواجهة لعرض السبب بدل ترك المستخدم أمام «0 مخالفة» بلا تفسير.
        """
        return list(self._last_detector_failures)

    def readiness(self, video_id: int) -> VideoReadiness:
        """يفحص متطلبات الكواشف لمقطع — لعرضها في الواجهة قبل الاستخراج.

        كل كاشف يعود مبكراً بقائمة فارغة عند غياب متطلبه (منطقة/معايرة/tracks)،
        وهذا الفحص يجعل السبب مرئياً بدل الفشل الصامت.
        """
        return readiness_for(self._db, video_id)

    def readiness_bulk(self, video_ids: list[int]) -> dict[int, VideoReadiness]:
        """جاهزية دفعة مقاطع بعدد استعلامات ثابت — للجداول (انظر `core/readiness.py`)."""
        return readiness_bulk(self._db, video_ids)

    def _read_plates(
        self,
        candidates: list[Any],
        detections: list[Detection],
        video_filepath: str | None,
    ) -> dict[int, tuple[str | None, float | None]]:
        """يقرأ لوحة كل مخالفة لها track (فهرس المخالفة → (نص، ثقة)).

        يُتخطّى بصمت إن لم توجد كشوفات لوحات أو تعذّر بناء مزوّد الإطارات — فلا
        يؤثّر على المسار الشائع (بلا فيديو/لوحات) ولا يبطئ الاختبارات.
        """
        has_plate_dets = any(d.class_name == "license_plate" for d in detections)
        if not has_plate_dets:
            return {}
        provider = self._build_frame_provider(video_filepath)
        if provider is None:
            return {}

        from app.core.plate_reader import plate_detections_for_track, read_plate_for_crops
        from app.core.rules import build_tracks, detections_by_frame

        tracks_by_id = {t.track_id: t for t in build_tracks(detections)}
        by_frame = detections_by_frame(detections)
        ocr = self._resolve_ocr_service()

        out: dict[int, tuple[str | None, float | None]] = {}
        try:
            for i, cand in enumerate(candidates):
                track_id = getattr(cand, "track_id", None)
                track = tracks_by_id.get(track_id) if track_id is not None else None
                if track is None:
                    continue
                track_bboxes = {d.frame_no: d.bbox for d in track.detections}
                crops = plate_detections_for_track(track_bboxes, by_frame)
                if not crops:
                    continue
                read = read_plate_for_crops(crops, provider, ocr)
                if read.text and read.confidence > 0:
                    out[i] = (read.text, float(read.confidence))
        finally:
            if self._frame_provider_factory is None:
                # أنشأناه داخلياً — نغلقه
                close = getattr(provider, "close", None)
                if callable(close):
                    close()
        return out

    def _build_frame_provider(self, video_filepath: str | None) -> Any:
        if self._frame_provider_factory is not None:
            return self._frame_provider_factory(video_filepath or "")
        if video_filepath is None or not Path(video_filepath).exists():
            return None
        try:
            from app.core.frame_sampler import FrameSampler

            return FrameSampler(video_filepath)
        except Exception as exc:  # noqa: BLE001
            logger.warning("تعذّر فتح الفيديو لقراءة اللوحات: %s", exc)
            return None

    def _resolve_ocr_service(self) -> Any:
        if self._ocr_service is not None:
            return self._ocr_service
        from app.core.ocr import OCRService

        self._ocr_service = OCRService()
        return self._ocr_service

    def _fps_for_video(self, video_id: int) -> float:
        row = self._db.fetch_one("SELECT fps FROM videos WHERE id = ?", (video_id,))
        return float(row[0]) if row and row[0] else 30.0

    def _video_filepath(self, video_id: int) -> str | None:
        row = self._db.fetch_one("SELECT filepath FROM videos WHERE id = ?", (video_id,))
        return str(row[0]) if row and row[0] else None

    # ============================================
    # تخزين داخلي
    # ============================================
    def _store_detections(
        self,
        video_id: int,
        detections: list[Detection],
        config: AnalysisConfig,
        model_classes: frozenset[str] | None,
    ) -> None:
        """يستبدل كشوفات المقطع بالجديدة **في معاملة واحدة**.

        بلا معاملة، أي فشل في الإدراج يترك المقطع بلا كشوفات بعد حذف القديمة،
        فتعود الكواشف بصفر مخالفة.
        """
        with self._db.transaction():
            self._db.execute("DELETE FROM detections WHERE video_id = ?", (video_id,))
            if detections:
                self._db.insert_columns("detections", _detection_columns(video_id, detections))
            self._db.execute(
                "INSERT OR REPLACE INTO analysis_runs "
                "(video_id, model_name, model_classes, frame_stride, analyzed_at) "
                "VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)",
                (
                    video_id,
                    config.model_path.name,
                    json.dumps(sorted(model_classes)) if model_classes is not None else None,
                    max(1, config.frame_stride),
                ),
            )
            self._db.execute(
                "UPDATE videos SET status = ? WHERE id = ?",
                (VideoStatus.PRELABELED.value, video_id),
            )
        self._db.checkpoint()


def _detection_columns(video_id: int, detections: list[Detection]) -> dict[str, np.ndarray]:
    """الكشوفات كأعمدة NumPy لـ`Database.insert_columns`."""
    boxes = np.array([d.bbox for d in detections], dtype=np.float64)
    return {
        "video_id": np.full(len(detections), video_id, dtype=np.int32),
        "frame_no": np.array([d.frame_no for d in detections], dtype=np.int32),
        "timestamp_ms": np.array([d.timestamp_ms for d in detections], dtype=np.int32),
        "class_name": np.array([d.class_name for d in detections], dtype=object),
        "confidence": np.array([d.confidence for d in detections], dtype=np.float64),
        "bbox_x1": boxes[:, 0],
        "bbox_y1": boxes[:, 1],
        "bbox_x2": boxes[:, 2],
        "bbox_y2": boxes[:, 3],
        "track_id": np.ma.masked_array(
            [d.track_id if d.track_id is not None else 0 for d in detections],
            mask=[d.track_id is None for d in detections],
            dtype=np.int32,
        ),
    }


__all__ = [
    "AnalysisCancelledError",
    "AnalysisConfig",
    "AnalysisResult",
    "AnalyzerService",
    "Detection",
    "InferenceCallable",
    "VideoReadiness",
]


# يُستخدم في exporter
def detections_grouped_by_frame(detections: Iterable[Detection]) -> dict[int, list[Detection]]:
    """يُجمّع الكشوفات بحسب رقم الفريم."""
    groups: dict[int, list[Detection]] = {}
    for d in detections:
        groups.setdefault(d.frame_no, []).append(d)
    return groups


def detections_to_json(detections: Iterable[Detection]) -> str:
    """يُسلسل الكشوفات إلى JSON."""
    return json.dumps(
        [
            {
                "frame_no": d.frame_no,
                "timestamp_ms": d.timestamp_ms,
                "class_name": d.class_name,
                "confidence": d.confidence,
                "bbox": d.bbox,
                "track_id": d.track_id,
            }
            for d in detections
        ],
        ensure_ascii=False,
    )

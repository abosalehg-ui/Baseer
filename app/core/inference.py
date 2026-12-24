"""الاستدلال الفعلي عبر ultralytics — من ملف فيديو إلى كشوفات بأسماء المشروع.

منفصل عن `analyzer.py` لأن تلك الخدمة تخزّن وتستخرج، ولا يجب أن تعرف torch.
الاستيراد الثقيل كسول: لا يُحمَّل ultralytics إلا عند تشغيل استدلال حقيقي.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.constants import (
    DEFAULT_CONFIDENCE_THRESHOLD,
    DEFAULT_IOU_THRESHOLD,
    canonical_class_name,
)
from app.core.model_integrity import verify_model_file

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Detection:
    """كشف واحد في فريم واحد."""

    frame_no: int
    timestamp_ms: int
    class_name: str
    confidence: float
    bbox: tuple[float, float, float, float]  # x1, y1, x2, y2
    track_id: int | None = None


@dataclass(frozen=True)
class AnalysisConfig:
    """إعدادات تشغيل التحليل."""

    model_path: Path
    confidence: float = DEFAULT_CONFIDENCE_THRESHOLD
    iou: float = DEFAULT_IOU_THRESHOLD
    imgsz: int = 640
    device: str | int = 0
    frame_stride: int = 1
    max_frames: int | None = None
    # التتبع مفعّل افتراضياً: بدون track_id تُهمَل كل الكشوفات في build_tracks
    # وتعود كل الكواشف بصفر مخالفات (كلها track-based).
    enable_tracking: bool = True


class AnalysisCancelledError(RuntimeError):
    """أُوقف الاستدلال بطلب المستخدم — الكشوفات السابقة للمقطع لم تُمسّ."""


@dataclass
class InferenceRun:
    """قناة بين الخدمة والاستدلال الجاري: إيقاف وتقدّم وفئات النموذج."""

    should_stop: Callable[[], bool] | None = None
    # (الإطارات المعالجة، الإجمالي) — الإجمالي 0 إن تعذّرت معرفته
    progress_cb: Callable[[int, int], None] | None = None
    # يملؤها الاستدلال؛ None يعني أن فئات النموذج غير معروفة
    model_classes: frozenset[str] | None = None

    def check_cancelled(self) -> None:
        if self.should_stop is not None and self.should_stop():
            raise AnalysisCancelledError("أُوقف الاستدلال بطلب المستخدم")

    def report(self, done: int, total: int) -> None:
        if self.progress_cb is not None:
            self.progress_cb(done, total)


def resolve_device(device: str | int) -> str | int:
    """يعود إلى المعالج مع تحذير لو طُلبت بطاقة رسوم غير متاحة لـtorch."""
    if str(device) in {"cpu", "mps"}:
        return device
    try:
        import torch

        if torch.cuda.is_available():
            return device
    except ImportError:  # ultralytics سيبلّغ عن غياب torch برسالته
        return device
    logger.warning("لا تتوفر بطاقة CUDA لـtorch — سيعمل على المعالج (CPU) وسيكون أبطأ بكثير")
    return "cpu"


def run_yolo(filepath: Path, config: AnalysisConfig, run: InferenceRun) -> Iterator[Detection]:
    """يُجري الاستدلال إطاراً إطاراً، ويفحص الإيقاف قبل كل إطار."""
    try:
        from ultralytics import YOLO
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("يحتاج ultralytics — ثبّت requirements.txt") from exc

    # ملف `.pt` حمولة pickle تُنفِّذ كوداً عند التحميل: نطابق بصمته المسجَّلة
    # بجواره **قبل** تمريره لـYOLO. الاختلاف يرفع استثناءً ويمنع التحميل.
    verify_model_file(config.model_path)

    model = YOLO(str(config.model_path))
    names = getattr(model, "names", None) or {}
    if names:
        run.model_classes = frozenset(canonical_class_name(str(n)) for n in names.values())

    stream = model.track if config.enable_tracking else model.predict
    # نُمرّر vid_stride لـ ultralytics ليتخطّى الإطارات على مستوى فك التشفير/الاستدلال
    # بدل الاستدلال على كل الإطارات ثم رميها — توفير مباشر بنسبة stride.
    stride = max(1, config.frame_stride)
    results = stream(
        source=str(filepath),
        conf=config.confidence,
        iou=config.iou,
        imgsz=config.imgsz,
        device=resolve_device(config.device),
        vid_stride=stride,
        stream=True,
        verbose=False,
    )

    fps, total_frames = _probe_video(filepath)
    if config.max_frames:
        limit = config.max_frames * stride
        total_frames = min(total_frames, limit) if total_frames else limit
    for kept_idx, frame_result in enumerate(results):
        run.check_cancelled()
        if config.max_frames and kept_idx >= config.max_frames:
            break
        # ultralytics يُرجع فقط الإطارات المُبقاة؛ رقم الإطار الحقيقي = المؤشر × stride
        real_frame_no = kept_idx * stride
        yield from detections_from_frame(frame_result, real_frame_no, fps)
        run.report(min(real_frame_no + stride, total_frames or real_frame_no + 1), total_frames)


def _probe_video(filepath: Path) -> tuple[float, int]:
    """(fps، عدد الإطارات التقريبي) — ‏30 و0 عند تعذّر قراءة الملف."""
    try:
        from app.utils.video_utils import extract_metadata

        meta = extract_metadata(filepath)
    except Exception:  # noqa: BLE001
        return 30.0, 0
    fps = float(meta.fps or 30.0)
    return fps, round((meta.duration_sec or 0.0) * fps)


def detections_from_frame(frame_result: Any, frame_idx: int, fps: float) -> list[Detection]:
    """يحوّل ناتج ultralytics لإطار واحد إلى قائمة Detection."""
    boxes = getattr(frame_result, "boxes", None)
    if boxes is None or len(boxes) == 0:
        return []

    names = getattr(frame_result, "names", None) or {}
    xyxy = boxes.xyxy.cpu().numpy()
    conf = boxes.conf.cpu().numpy()
    cls = boxes.cls.cpu().numpy().astype(int)
    track_ids = (
        boxes.id.cpu().numpy().astype(int) if getattr(boxes, "id", None) is not None else None
    )

    timestamp_ms = int(1000 * frame_idx / max(fps, 1e-6))
    out: list[Detection] = []
    for i in range(len(xyxy)):
        x1, y1, x2, y2 = xyxy[i].tolist()
        class_id = int(cls[i])
        out.append(
            Detection(
                frame_no=frame_idx,
                timestamp_ms=timestamp_ms,
                class_name=canonical_class_name(str(names.get(class_id, class_id))),
                confidence=float(conf[i]),
                bbox=(float(x1), float(y1), float(x2), float(y2)),
                track_id=int(track_ids[i]) if track_ids is not None else None,
            )
        )
    return out


def collect_detections(source: Iterable[Detection], run: InferenceRun) -> list[Detection]:
    """يجمع كشوفات الاستدلال، ويتوقف بينها عند طلب الإيقاف."""
    out: list[Detection] = []
    for detection in source:
        run.check_cancelled()
        out.append(detection)
    # الإيقاف قد يُطلب بعد آخر كشف وقبل التخزين
    run.check_cancelled()
    return out


__all__ = [
    "AnalysisCancelledError",
    "AnalysisConfig",
    "Detection",
    "InferenceRun",
    "collect_detections",
    "detections_from_frame",
    "resolve_device",
    "run_yolo",
]

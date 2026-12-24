"""كاشف عدم لبس الخوذة — راكب دراجة بلا خوذة لفترة متواصلة."""

from __future__ import annotations

from app.constants import ViolationType
from app.core.analyzer import Detection
from app.core.violations import (
    BaseViolationDetector,
    Track,
    ViolationCandidate,
    Zone,
    bbox_above,
    frame_step,
    longest_run,
)
from app.utils.geometry import BBox, bbox_center

# الجزء العلوي من صندوق الراكب الذي يُتوقَّع فيه الرأس. الهامش فوق الصندوق لأن
# بعض النماذج ترسم صندوق الشخص من الجبهة فيخرج مركز الخوذة قليلاً فوقه.
HEAD_ZONE_RATIO = 0.5
HEAD_MARGIN_RATIO = 0.1


def helmet_on_rider(helmet: BBox, rider: BBox) -> bool:
    """هل مركز الخوذة عند رأس الراكب؟

    المقارنة بالراكب لا بالدراجة: الخوذة صغيرة وفوق الدراجة، فتقاطعها (IoU) مع
    صندوق الدراجة يقارب الصفر حتى وهي ملبوسة.
    """
    hx, hy = bbox_center(helmet)
    height = rider[3] - rider[1]
    top = rider[1] - HEAD_MARGIN_RATIO * height
    return rider[0] <= hx <= rider[2] and top <= hy <= rider[1] + HEAD_ZONE_RATIO * height


class NoHelmetDetector(BaseViolationDetector):
    """motorcycle مع person بلا helmet عند رأسه لـ > 2 ثانية متواصلة."""

    required_classes = frozenset({"helmet"})

    def __init__(
        self,
        *,
        min_duration_sec: float = 2.0,
        max_gap_frames: int = 2,
    ) -> None:
        self._min_duration_sec = min_duration_sec
        # عيّنات مفقودة مسموحة داخل الفترة (كشف مفقود عابر لا يقطع المخالفة)
        self._max_gap_frames = max_gap_frames

    def detect(
        self,
        tracks: list[Track],
        frame_detections: dict[int, list[Detection]],
        zones: list[Zone],
        fps: float,
    ) -> list[ViolationCandidate]:
        violations: list[ViolationCandidate] = []
        for track in tracks:
            if track.class_name != "motorcycle":
                continue
            no_helmet_frames: list[int] = []
            for det in track.detections:
                same_frame = frame_detections.get(det.frame_no, [])
                riders = [
                    d.bbox
                    for d in same_frame
                    if d.class_name == "person" and bbox_above(d.bbox, det.bbox)
                ]
                if not riders:
                    continue
                has_helmet = any(
                    d.class_name == "helmet" and any(helmet_on_rider(d.bbox, r) for r in riders)
                    for d in same_frame
                )
                if not has_helmet:
                    no_helmet_frames.append(det.frame_no)

            run = longest_run(
                no_helmet_frames,
                fps=fps,
                step=frame_step(d.frame_no for d in track.detections),
                max_missing=self._max_gap_frames,
            )
            if run is None or run.seconds < self._min_duration_sec:
                continue

            run_frames = [f for f in no_helmet_frames if run.start <= f <= run.end]
            frame_to_ms = {d.frame_no: d.timestamp_ms for d in track.detections}
            violations.append(
                ViolationCandidate(
                    violation_type=ViolationType.NO_HELMET,
                    track_id=track.track_id,
                    start_ms=frame_to_ms.get(run.start, track.start_ms),
                    end_ms=frame_to_ms.get(run.end, track.end_ms),
                    confidence=0.80,
                    evidence_frames=run_frames[:5],
                    notes=f"دراجة بدون خوذة لـ {run.seconds:.1f} ثانية متواصلة",
                )
            )
        return violations


__all__ = ["NoHelmetDetector"]

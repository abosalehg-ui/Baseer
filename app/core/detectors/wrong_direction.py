"""كاشف السير بالاتجاه المعاكس — مقارنة باتجاه المسار أو بالاتجاه السائد."""

from __future__ import annotations

import math

from app.constants import ViolationType
from app.core.analyzer import Detection
from app.core.violations import BaseViolationDetector, Track, ViolationCandidate, Zone
from app.utils.geometry import angle_diff, bbox_center, heading_angle, point_in_polygon

# «عكس الاتجاه» = فرق 180° بتفاوت 60°
OPPOSITE_MIN_ANGLE = math.pi * 2 / 3


class WrongDirectionDetector(BaseViolationDetector):
    """مركبة تتحرك عكس الاتجاه المسموح > 80% من حركتها لمدة > 2 ثانية.

    الاتجاه المسموح يأتي من أحد مصدرين:

    1. مناطق `lane_direction` إن رُسمت: كل مركبة تُقاس باتجاه المنطقة التي هي
       فيها، والمركبة خارج كل المناطق لا يُحكم عليها.
    2. الاتجاه السائد في المقطع، بشرط أن يسير فيه 90% من المركبات. الشارع
       باتجاهين لا يحقق الشرط، فلا يصدر الكاشف حكماً بدل أن يخالف الاتجاه الأقل.
    """

    def __init__(
        self,
        *,
        min_duration_sec: float = 2.0,
        opposite_threshold: float = 0.8,
        min_one_way_share: float = 0.9,
    ) -> None:
        self._min_duration_sec = min_duration_sec
        self._opposite_threshold = opposite_threshold
        self._min_one_way_share = min_one_way_share

    def detect(
        self,
        tracks: list[Track],
        frame_detections: dict[int, list[Detection]],
        zones: list[Zone],
        fps: float,
    ) -> list[ViolationCandidate]:
        vehicles = [
            t
            for t in tracks
            if t.class_name in ("vehicle", "motorcycle") and len(t.detections) >= 2
        ]
        lanes = [z for z in zones if z.zone_type == "lane_direction" and len(z.polygon) >= 3]
        if lanes:
            found = (self._check_in_lanes(t, lanes) for t in vehicles)
            return [v for v in found if v is not None]

        prevailing = self._prevailing_direction(vehicles)
        if prevailing is None:
            return []
        found = (
            self._check(t, t.detections, prevailing, "حركة عكسية للاتجاه السائد") for t in vehicles
        )
        return [v for v in found if v is not None]

    def _check_in_lanes(self, track: Track, lanes: list[Zone]) -> ViolationCandidate | None:
        """يقيس حركة المركبة داخل كل منطقة اتجاه مرّت بها."""
        for lane in lanes:
            inside = [
                d for d in track.detections if point_in_polygon(bbox_center(d.bbox), lane.polygon)
            ]
            allowed = heading_angle(lane.polygon[0], lane.polygon[1])
            violation = self._check(track, inside, allowed, "حركة عكس اتجاه المسار")
            if violation is not None:
                return violation
        return None

    def _check(
        self, track: Track, detections: list[Detection], allowed: float, reason: str
    ) -> ViolationCandidate | None:
        if len(detections) < 2:
            return None
        duration_s = (detections[-1].timestamp_ms - detections[0].timestamp_ms) / 1000.0
        if duration_s < self._min_duration_sec:
            return None
        ratio = _opposite_ratio(detections, allowed)
        if ratio < self._opposite_threshold:
            return None
        return ViolationCandidate(
            violation_type=ViolationType.WRONG_DIRECTION,
            track_id=track.track_id,
            start_ms=detections[0].timestamp_ms,
            end_ms=detections[-1].timestamp_ms,
            confidence=min(0.95, ratio),
            evidence_frames=[d.frame_no for d in detections[:: max(1, len(detections) // 3)]],
            notes=f"{ratio:.0%} {reason}",
        )

    def _prevailing_direction(self, tracks: list[Track]) -> float | None:
        """الاتجاه السائد، أو None لو العيّنة صغيرة أو الشارع ليس باتجاه واحد."""
        if len(tracks) < 3:
            return None
        angles = [heading_angle(t.centers[0], t.centers[-1]) for t in tracks]
        prevailing = math.atan2(sum(map(math.sin, angles)), sum(map(math.cos, angles)))
        aligned = sum(1 for a in angles if angle_diff(a, prevailing) <= math.pi / 2)
        return prevailing if aligned / len(angles) >= self._min_one_way_share else None


def _opposite_ratio(detections: list[Detection], allowed: float) -> float:
    """نسبة خطوات الحركة التي تعاكس الاتجاه المسموح."""
    centers = [bbox_center(d.bbox) for d in detections]
    opposite = sum(
        1
        for a, b in zip(centers, centers[1:], strict=False)
        if a != b and angle_diff(heading_angle(a, b), allowed) > OPPOSITE_MIN_ANGLE
    )
    return opposite / (len(centers) - 1)


__all__ = ["WrongDirectionDetector"]

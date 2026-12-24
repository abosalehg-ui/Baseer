"""صحة أحكام الكواشف: اتجاه السير، المدد المتواصلة، وثباتها مع `frame_stride`."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.analyzer import AnalysisConfig, AnalyzerService, Detection
from app.core.db import Database
from app.core.detectors import (
    FollowingDistanceDetector,
    NoHelmetDetector,
    WrongDirectionDetector,
)
from app.core.violations import (
    Zone,
    build_tracks,
    detections_by_frame,
    frame_step,
    longest_run,
)
from app.core.zones import ZoneService

FPS = 10.0


def _det(frame: int, track: int, name: str, box: tuple[float, float, float, float]) -> Detection:
    return Detection(frame, int(frame * 1000 / FPS), name, 0.9, box, track)


def _car(track: int, *, eastward: bool, y: float, frames: int = 60) -> list[Detection]:
    out = []
    for f in range(frames):
        x = f * 5.0 if eastward else 300.0 - f * 5.0
        out.append(_det(f, track, "vehicle", (x, y, x + 10, y + 10)))
    return out


def _wrong_way(dets: list[Detection], zones: list[Zone]) -> list[int | None]:
    found = WrongDirectionDetector().detect(
        build_tracks(dets), detections_by_frame(dets), zones, fps=FPS
    )
    return sorted(v.track_id for v in found if v.track_id is not None)


# ============================================
# السير عكس الاتجاه
# ============================================
def _two_way_street(east: int, west: int) -> list[Detection]:
    dets: list[Detection] = []
    for i in range(east):
        dets += _car(i + 1, eastward=True, y=0)
    for i in range(west):
        dets += _car(100 + i, eastward=False, y=100)
    return dets


@pytest.mark.parametrize(("east", "west"), [(6, 3), (5, 5), (8, 2)])
def test_two_way_street_accuses_nobody(east: int, west: int) -> None:
    assert _wrong_way(_two_way_street(east, west), []) == []


def test_lane_direction_zones_judge_each_lane_by_its_arrow() -> None:
    """الضلع الأول هو الاتجاه المسموح: المسار العلوي شرقاً والسفلي غرباً."""
    zones = [
        Zone("lane_direction", [(0, -20), (400, -20), (400, 50), (0, 50)]),
        Zone("lane_direction", [(400, 80), (0, 80), (0, 140), (400, 140)]),
    ]
    dets = _two_way_street(6, 3)
    assert _wrong_way(dets, zones) == []
    # مركبة غرباً داخل المسار الشرقي، وأخرى خارج كل المناطق
    dets += _car(200, eastward=False, y=10) + _car(201, eastward=False, y=500)
    assert _wrong_way(dets, zones) == [200]


def test_lane_direction_zone_needs_an_area_and_a_direction(tmp_db: Database) -> None:
    tmp_db.execute("INSERT INTO videos (filepath, filename) VALUES ('a', 'a')")
    vid = int(tmp_db.fetch_one("SELECT id FROM videos")[0])
    service = ZoneService(db=tmp_db)
    with pytest.raises(ValueError, match="3 نقاط"):
        service.add_zone(vid, "lane_direction", [(0, 0), (1, 1)])
    with pytest.raises(ValueError, match="اتجاه السير"):
        service.add_zone(vid, "lane_direction", [(0, 0), (0, 0), (5, 5)])
    service.add_zone(vid, "lane_direction", [(0, 0), (9, 0), (9, 9)])


# ============================================
# الخوذة ومدد المخالفات
# ============================================
def _ride(stride: int, *, helmet: bool, seconds: int = 10) -> list[Detection]:
    dets = []
    for f in range(0, int(seconds * FPS), stride):
        dets.append(_det(f, 1, "motorcycle", (100, 200, 150, 280)))
        dets.append(_det(f, 2, "person", (110, 120, 140, 240)))
        if helmet:
            dets.append(_det(f, 3, "helmet", (117, 112, 133, 130)))
    return dets


@pytest.mark.parametrize("stride", [1, 3, 5, 10])
def test_no_helmet_verdict_is_independent_of_stride(stride: int) -> None:
    detector = NoHelmetDetector(min_duration_sec=2.0)
    for helmet, expected in ((True, 0), (False, 1)):
        dets = _ride(stride, helmet=helmet)
        found = detector.detect(build_tracks(dets), detections_by_frame(dets), [], fps=FPS)
        assert len(found) == expected
        if found:
            assert found[0].end_ms - found[0].start_ms >= 8_900


def test_helmet_held_low_does_not_count_as_worn() -> None:
    dets = _ride(1, helmet=False)
    dets += [_det(f, 9, "helmet", (115, 215, 135, 235)) for f in range(100)]  # في اليد
    found = NoHelmetDetector().detect(build_tracks(dets), detections_by_frame(dets), [], fps=FPS)
    assert len(found) == 1


def test_longest_run_scales_gap_with_step() -> None:
    assert frame_step([0, 10, 20, 40]) == 10
    run = longest_run([0, 10, 20, 40, 200], fps=10, step=10)
    assert run is not None and (run.start, run.end) == (0, 40)
    assert run.seconds == pytest.approx(5.0)
    assert longest_run([], fps=10) is None


def _pair(close_frames: set[int], total: int = 300) -> list[Detection]:
    """مركبتان بسرعة 20 م/ث؛ المسافة 4م في `close_frames` و60م في غيرها."""
    dets = []
    for f in range(total):
        y = f * 2.0  # الحركة رأسية في الصورة؛ المسار نفسه = نفس x
        gap = 4.0 if f in close_frames else 60.0
        dets.append(_det(f, 1, "vehicle", (0, y, 2, y + 4)))
        dets.append(_det(f, 2, "vehicle", (0, y + 4 + gap, 2, y + 8 + gap)))
    return dets


def test_following_distance_uses_continuous_time() -> None:
    """لحظتا اقتراب تفصلهما 29 ثانية ليستا «29 ثانية»."""
    detector = FollowingDistanceDetector(meters_per_px=1.0)

    def run(close: set[int]) -> list:
        dets = _pair(close)
        return detector.detect(build_tracks(dets), detections_by_frame(dets), [], fps=FPS)

    assert run({5, 6, 290, 291}) == []
    found = run(set(range(100, 160)))
    assert len(found) == 1
    assert 9_000 <= found[0].start_ms <= 10_500
    assert 15_000 <= found[0].end_ms <= 17_000
    assert "سرعة التابع" in found[0].notes


# ============================================
# إعادة الاستخراج لا تمحو المراجعة البشرية
# ============================================
def test_reextraction_keeps_reviewed_violations(tmp_db: Database, tmp_path: Path) -> None:
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"\x00")
    tmp_db.execute(
        "INSERT INTO videos (filepath, filename, fps) VALUES (?, 'c.mp4', 10)", (str(clip),)
    )
    vid = int(tmp_db.fetch_one("SELECT id FROM videos")[0])
    # دراجتان متباعدتان بلا خوذة
    dets = _ride(1, helmet=False)
    dets += [
        Detection(
            d.frame_no,
            d.timestamp_ms,
            d.class_name,
            d.confidence,
            (d.bbox[0] + 500, d.bbox[1], d.bbox[2] + 500, d.bbox[3]),
            (d.track_id or 0) + 50,
        )
        for d in _ride(1, helmet=False)
    ]
    service = AnalyzerService(db=tmp_db, inference_fn=lambda _p, _c: dets)
    service.analyze_video(vid, AnalysisConfig(model_path=Path("m.pt")))
    assert service.extract_violations(vid) == 2

    tmp_db.execute(
        "UPDATE violations SET review_status = 'false_positive', notes = 'خوذة سوداء' "
        "WHERE track_id = 1"
    )
    assert service.count_auto_violations([vid]) == (1, 1)
    before = tmp_db.fetch_one("SELECT id FROM violations WHERE track_id = 1")[0]

    assert service.extract_violations(vid) == 1  # المُراجَعة لا تُعاد
    rows = tmp_db.fetch_all("SELECT track_id, review_status, notes FROM violations ORDER BY 1")
    assert [r[0] for r in rows] == [1, 51]
    assert rows[0][1:] == ("false_positive", "خوذة سوداء")
    assert tmp_db.fetch_one("SELECT id FROM violations WHERE track_id = 1")[0] == before

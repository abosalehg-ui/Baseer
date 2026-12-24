"""عقد الأسماء بين النموذج والكواشف — باستدلال ultralytics مُحاكى بأسماء COCO.

كل اختبار آخر يحقن كشوفات بأسماء المشروع الجاهزة (`vehicle`، `helmet`)، بينما
النموذج المنزَّل افتراضياً (COCO) يقول `car` ولا يعرف الخوذة. هذا الملف يمرّ
على `run_yolo` نفسه حتى لا تعود الفجوة.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import numpy as np
import pytest

from app.core.analyzer import AnalysisCancelledError, AnalysisConfig, AnalyzerService
from app.core.db import Database
from app.core.zones import ZoneService

COCO = {0: "person", 2: "car", 3: "motorcycle", 5: "bus", 7: "truck", 9: "traffic light"}
CUSTOM = {0: "vehicle", 1: "motorcycle", 2: "person", 3: "traffic_light_red", 6: "helmet"}


class _Tensor:
    def __init__(self, values: object) -> None:
        self._values = np.array(values)

    def cpu(self) -> _Tensor:
        return self

    def numpy(self) -> np.ndarray:
        return self._values


class _Boxes:
    def __init__(self, rows: list[tuple[int, int, tuple[float, ...]]]) -> None:
        self._rows = rows
        self.cls = _Tensor([r[0] for r in rows])
        self.id = _Tensor([r[1] for r in rows])
        self.xyxy = _Tensor([r[2] for r in rows])
        self.conf = _Tensor([0.9] * len(rows))

    def __len__(self) -> int:
        return len(self._rows)


def _install_fake_yolo(
    monkeypatch: pytest.MonkeyPatch,
    names: dict[int, str],
    frames: list[list[tuple[int, int, tuple[float, ...]]]],
) -> list[dict[str, object]]:
    """يضع ultralytics وtorch وهميين؛ يعيد قائمة وسائط `track` للفحص."""
    calls: list[dict[str, object]] = []

    class _YOLO:
        def __init__(self, _path: str) -> None:
            self.names = names

        def track(self, **kwargs: object):  # type: ignore[no-untyped-def]
            calls.append(kwargs)
            for rows in frames:
                yield types.SimpleNamespace(boxes=_Boxes(rows), names=names)

    ultralytics = types.ModuleType("ultralytics")
    ultralytics.YOLO = _YOLO  # type: ignore[attr-defined]
    torch = types.ModuleType("torch")
    torch.cuda = types.SimpleNamespace(is_available=lambda: False)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "ultralytics", ultralytics)
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setattr("app.core.inference._probe_video", lambda _path: (10.0, len(frames)))
    return calls


def _seed(db: Database, tmp_path: Path) -> int:
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"\x00" * 64)
    db.execute(
        "INSERT INTO videos (filepath, filename, fps, status) VALUES (?, 'clip.mp4', 10, 'imported')",
        (str(clip),),
    )
    return int(db.fetch_one("SELECT id FROM videos")[0])


def _config(tmp_path: Path) -> AnalysisConfig:
    model = tmp_path / "yolov8x.pt"
    model.write_bytes(b"model")
    return AnalysisConfig(model_path=model)


def _parked_car_and_rider(car_id: int) -> list[list[tuple[int, int, tuple[float, ...]]]]:
    """سيارة واقفة 60 ثانية، ودراجة وراكبها بلا كشف خوذة (COCO لا يعرفها)."""
    motorcycle, person = 3, 0
    return [
        [
            (car_id, 1, (10.0, 10.0, 50.0, 50.0)),
            (motorcycle, 2, (100.0, 200.0, 150.0, 280.0)),
            (person, 3, (110.0, 150.0, 140.0, 220.0)),
        ]
        for _ in range(620)
    ]


@pytest.mark.parametrize("coco_id", [2, 5, 7])
def test_coco_vehicle_reaches_detectors_as_vehicle(
    tmp_db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, coco_id: int
) -> None:
    """`car`/`bus`/`truck` تصل الكواشف باسم `vehicle` وتنتج مخالفة."""
    _install_fake_yolo(monkeypatch, COCO, _parked_car_and_rider(coco_id))
    video_id = _seed(tmp_db, tmp_path)
    service = AnalyzerService(db=tmp_db)
    service.analyze_video(video_id, _config(tmp_path))
    ZoneService(db=tmp_db).add_zone(video_id, "no_parking", [(0, 0), (60, 0), (60, 60), (0, 60)])

    service.extract_violations(video_id)
    types_found = {r[0] for r in tmp_db.fetch_all("SELECT violation_type FROM violations")}
    assert types_found == {"illegal_parking"}, "المركبة لم تُعرف، أو حُكم على الراكب بلا خوذة"


def test_readiness_names_detectors_the_model_cannot_serve(
    tmp_db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video_id = _seed(tmp_db, tmp_path)
    service = AnalyzerService(db=tmp_db)

    _install_fake_yolo(monkeypatch, COCO, _parked_car_and_rider(2)[:3])
    service.analyze_video(video_id, _config(tmp_path))
    blocked = " ".join(service.readiness(video_id).blocked_detectors)
    assert "الخوذة" in blocked and "traffic_light_red" in blocked

    _install_fake_yolo(monkeypatch, CUSTOM, [[(0, 1, (0.0, 0.0, 9.0, 9.0))]])
    service.analyze_video(video_id, _config(tmp_path))
    blocked = " ".join(service.readiness(video_id).blocked_detectors)
    assert "الخوذة" not in blocked and "traffic_light_red" not in blocked


def test_missing_cuda_falls_back_to_cpu(
    tmp_db: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls = _install_fake_yolo(monkeypatch, COCO, _parked_car_and_rider(2)[:1])
    AnalyzerService(db=tmp_db).analyze_video(_seed(tmp_db, tmp_path), _config(tmp_path))
    assert calls[0]["device"] == "cpu"
    assert "CPU" in caplog.text


def test_cancel_inside_video_keeps_previous_detections(
    tmp_db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """الإيقاف يعمل حتى في إطارات بلا أي كشف، ولا يمسّ الكشوفات السابقة."""
    video_id = _seed(tmp_db, tmp_path)
    service = AnalyzerService(db=tmp_db)
    _install_fake_yolo(monkeypatch, COCO, _parked_car_and_rider(2)[:4])
    service.analyze_video(video_id, _config(tmp_path))
    before = service.detections_for_video(video_id)

    _install_fake_yolo(monkeypatch, COCO, [[] for _ in range(50)])
    seen: list[int] = []
    with pytest.raises(AnalysisCancelledError):
        service.analyze_video(
            video_id,
            _config(tmp_path),
            should_stop=lambda: len(seen) >= 3,
            progress_cb=lambda done, _total: seen.append(done),
        )
    assert seen == [1, 2, 3]
    assert service.detections_for_video(video_id) == before


def test_migration_normalises_legacy_coco_rows(tmp_path: Path) -> None:
    """قاعدة قديمة فيها `car`: الاسم يُوحَّد، والنموذج يُسجَّل بأنه لا يعرف الخوذة."""
    path = tmp_path / "old.duckdb"
    db = Database(path)
    db.init_schema()
    db.execute("DELETE FROM schema_migrations WHERE version = 3")
    db.execute("DROP TABLE analysis_runs")
    for name in ("a", "b"):
        db.execute("INSERT INTO videos (filepath, filename) VALUES (?, ?)", (name, name))
    first, second = (int(r[0]) for r in db.fetch_all("SELECT id FROM videos ORDER BY id"))
    for vid, cls in ((first, "car"), (first, "motorcycle"), (second, "vehicle")):
        db.execute(
            "INSERT INTO detections (video_id, frame_no, timestamp_ms, class_name) "
            "VALUES (?, 0, 0, ?)",
            (vid, cls),
        )
    db.close()

    db = Database(path)
    db.init_schema()
    try:
        names = {r[0] for r in db.fetch_all("SELECT class_name FROM detections")}
        assert names == {"vehicle", "motorcycle"}
        readiness = AnalyzerService(db=db).readiness_bulk([first, second])
        assert readiness[first].model_classes == {"vehicle", "motorcycle", "person"}
        assert readiness[second].model_classes is None
    finally:
        db.close()

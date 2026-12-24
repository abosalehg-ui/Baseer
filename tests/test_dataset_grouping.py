"""مجموعة البيانات من عدة مقاطع: الأسماء المكرّرة، ومنع تسرّب المقطع بين الأقسام."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.dataset import (
    DatasetService,
    collect_samples,
    split_samples,
    write_yolo_layout,
)


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _clip(root: Path, clip: str, frames: int, *, split_trees: bool) -> None:
    """مقطع بأسماء إطارات CVAT نفسها في كل مقطع (`frame_000001`)."""
    for i in range(frames):
        name = f"frame_{i:06d}"
        image = root / ("images" if split_trees else "") / clip / f"{name}.jpg"
        label = root / ("labels" if split_trees else "") / clip / f"{name}.txt"
        _write(image, f"{clip}-{i}")
        _write(label, f"0 0.{i + 1} 0.5 0.1 0.1 # {clip}-{i}\n")


@pytest.mark.parametrize("split_trees", [True, False])
def test_same_frame_names_in_different_clips_all_survive(tmp_path: Path, split_trees: bool) -> None:
    """ثلاثة مقاطع × 4 إطارات = 12 عينة، وكل صورة مع تصنيفها هي."""
    src = tmp_path / "src"
    for clip in ("a", "b", "c"):
        _clip(src, clip, 4, split_trees=split_trees)

    samples = collect_samples(src)
    assert len(samples) == 12

    out = write_yolo_layout(split_samples(samples), tmp_path / "out", copy_files=True)
    images = sorted((out / "images").rglob("*.jpg"))
    assert len(images) == 12
    for image in images:
        label = out / "labels" / image.parent.name / f"{image.stem}.txt"
        assert image.read_text() in label.read_text(), "التصنيف لا يخصّ هذه الصورة"


def test_images_and_labels_in_unrelated_folders_pair_by_unique_name(tmp_path: Path) -> None:
    _write(tmp_path / "photos" / "one.jpg", "x")
    _write(tmp_path / "annotations" / "one.txt", "0 0 0 0 0\n")
    assert [s.stem for s in collect_samples(tmp_path)] == ["one"]


@pytest.mark.parametrize("seed", range(5))
def test_no_clip_is_split_between_train_and_val(tmp_path: Path, seed: int) -> None:
    for i in range(10):
        _clip(tmp_path, f"clip{i}", 10, split_trees=False)
    split = split_samples(collect_samples(tmp_path), seed=seed)
    folders = [{s.image.parent.name for s in part} for part in (split.train, split.val, split.test)]
    assert not (folders[0] & folders[1] or folders[0] & folders[2] or folders[1] & folders[2])
    assert (len(split.train), len(split.val), len(split.test)) == (70, 20, 10)


def test_three_clips_leave_no_split_empty(tmp_path: Path) -> None:
    for name, frames in (("a", 50), ("b", 3), ("c", 2)):
        _clip(tmp_path, name, frames, split_trees=False)
    split = split_samples(collect_samples(tmp_path))
    assert split.train and split.val and split.test
    assert split.total == 55


def test_single_clip_is_split_by_time_with_a_warning(tmp_path: Path) -> None:
    src = tmp_path / "src"
    _clip(src, "only", 20, split_trees=False)
    _write(src / "only" / "stray.jpg", "x")
    split = split_samples(collect_samples(src))
    assert [s.stem for s in split.train] == [f"frame_{i:06d}" for i in range(14)]

    report = DatasetService().prepare(src, tmp_path / "out", copy_files=True)
    issues = " ".join(report.issues)
    assert "متفائلة" in issues
    assert "stray.jpg" in issues

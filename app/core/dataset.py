"""خدمة تجهيز الـ dataset — قراءة CVAT export وتقسيم train/val/test وتوليد dataset.yaml."""

from __future__ import annotations

import logging
import random
import re
import shutil
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from app.constants import DETECTION_CLASSES, SUPPORTED_VIDEO_EXTENSIONS

logger = logging.getLogger(__name__)


IMAGE_EXTENSIONS: tuple[str, ...] = (".jpg", ".jpeg", ".png", ".bmp", ".webp")
LABEL_EXTENSION: str = ".txt"

# ملفات يضعها CVAT بجانب التصنيفات وليست تصنيفات
_METADATA_FILES = frozenset({"train.txt", "valid.txt", "val.txt", "test.txt", "classes.txt"})
_FRAME_NUMBER = re.compile(r"[ _.-]*(frame)?[ _.-]*\d+$", re.IGNORECASE)


@dataclass(frozen=True)
class LabeledSample:
    """عينة واحدة من الـ dataset (صورة + ملف تصنيف)."""

    image: Path
    label: Path
    # المسار النسبي بلا لاحقة، مثل `clip_a/frame_000001`. CVAT يعيد أسماء الإطارات
    # نفسها في كل مقطع، فاسم الملف وحده لا يميّز العينة.
    key: str = ""

    @property
    def stem(self) -> str:
        return self.image.stem

    @property
    def group(self) -> str:
        """المقطع الذي جاءت منه العينة: المجلد + اسم الملف بلا رقم الإطار."""
        folder, _, name = (self.key or self.stem).rpartition("/")
        return f"{folder}/{_FRAME_NUMBER.sub('', name)}"


@dataclass
class DatasetSplit:
    """نتيجة تقسيم الـ dataset."""

    train: list[LabeledSample] = field(default_factory=list)
    val: list[LabeledSample] = field(default_factory=list)
    test: list[LabeledSample] = field(default_factory=list)
    # تنبيهات عن طريقة التقسيم — تظهر في تقرير التجهيز
    notes: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.train) + len(self.val) + len(self.test)


@dataclass
class ClassStats:
    """إحصاءات class واحد."""

    class_id: int
    class_name: str
    instances: int
    images: int


@dataclass
class DatasetReport:
    """تقرير شامل عن الـ dataset."""

    total_samples: int
    train_count: int
    val_count: int
    test_count: int
    per_class: list[ClassStats]
    issues: list[str] = field(default_factory=list)


# ============================================
# قراءة export من CVAT (YOLO 1.1)
# ============================================
def collect_samples(source_dir: Path | str) -> list[LabeledSample]:
    """يجمع العينات (صورة + label) من مجلد export، ويحذّر مما لا زوج له."""
    samples, unpaired = scan_source(source_dir)
    if unpaired:
        logger.warning("تُخطّي %d ملفاً بلا زوج (صورة/تصنيف) في %s", len(unpaired), source_dir)
    return samples


def scan_source(source_dir: Path | str) -> tuple[list[LabeledSample], list[Path]]:
    """(العينات، الملفات التي لا زوج لها) في مجلد export.

    يدعم ترتيبَي CVAT: الصورة والتصنيف متجاوران (`obj_train_data/`)، أو في شجرتين
    متوازيتين (`images/…` و`labels/…`).
    """
    src = Path(source_dir)
    if not src.is_dir():
        raise NotADirectoryError(f"مجلد المصدر غير موجود: {src}")

    images: dict[str, Path] = {}
    labels: dict[str, Path] = {}
    for path in sorted(src.rglob("*")):
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix in IMAGE_EXTENSIONS:
            images[_pair_key(path.relative_to(src))] = path
        elif suffix == LABEL_EXTENSION and path.name.lower() not in _METADATA_FILES:
            labels[_pair_key(path.relative_to(src))] = path

    samples = [LabeledSample(images[k], labels[k], k) for k in images.keys() & labels.keys()]
    lone_images = {k: p for k, p in images.items() if k not in labels}
    lone_labels = {k: p for k, p in labels.items() if k not in images}

    # الصور والتصنيفات في مجلدين بأسماء أخرى: نربط بالاسم متى كان فريداً في الجهتين
    image_stems = Counter(p.stem for p in lone_images.values())
    label_by_stem = {p.stem: k for k, p in lone_labels.items()}
    label_stems = Counter(p.stem for p in lone_labels.values())
    for key, image in list(lone_images.items()):
        if image_stems[image.stem] == 1 and label_stems[image.stem] == 1:
            label = lone_labels.pop(label_by_stem[image.stem])
            samples.append(LabeledSample(image, label, key))
            del lone_images[key]

    samples.sort(key=lambda s: _natural_order(s.key))
    return samples, [*lone_images.values(), *lone_labels.values()]


def _pair_key(relative: Path) -> str:
    """مفتاح مشترك بين الصورة وتصنيفها: المسار بلا لاحقة وبلا `images`/`labels`."""
    folders = list(relative.parent.parts)
    for i in reversed(range(len(folders))):
        if folders[i].lower() in {"images", "labels"}:
            del folders[i]
            break
    return "/".join([*folders, relative.stem])


def _natural_order(text: str) -> list[tuple[int, int, str]]:
    """ترتيب يضع `frame_2` قبل `frame_10`."""
    return [
        (0, int(part), "") if part.isdecimal() else (1, 0, part)
        for part in re.split(r"(\d+)", text)
        if part
    ]


# ============================================
# التقسيم
# ============================================
def split_samples(
    samples: list[LabeledSample],
    ratios: tuple[float, float, float] = (0.7, 0.2, 0.1),
    *,
    seed: int = 42,
) -> DatasetSplit:
    """يقسم العينات إلى train/val/test بشكل حتمي **وبالمقطع الكامل**.

    إطارات المقطع الواحد متشابهة جداً؛ لو توزّعت عشوائياً لقِيس النموذج على صور
    رآها تقريباً وخرج mAP متفائلاً. لذلك يذهب كل مقطع إلى قسم واحد، والنسب تقريبية.
    ولو كانت المقاطع أقل من الأقسام نقسم كل مقطع زمنياً (بلا خلط) مع تنبيه.
    """
    if not samples:
        return DatasetSplit()
    if not abs(sum(ratios) - 1.0) < 1e-6:
        raise ValueError(f"النسب يجب أن يكون مجموعها 1.0، الحالي: {sum(ratios)}")

    groups: dict[str, list[LabeledSample]] = {}
    for sample in sorted(samples, key=lambda s: _natural_order(s.key or s.stem)):
        groups.setdefault(sample.group, []).append(sample)

    wanted = [i for i, ratio in enumerate(ratios) if ratio > 0]
    if len(groups) < len(wanted):
        return _split_by_time(list(groups.values()), ratios)

    order = list(groups.values())
    random.Random(seed).shuffle(order)
    order.sort(key=len, reverse=True)
    parts: tuple[list[LabeledSample], ...] = ([], [], [])
    for index, group in enumerate(order):
        empty = [i for i in wanted if not parts[i]]
        # نحجز آخر المقاطع لأقسام ما زالت فارغة، وإلا فللقسم الأبعد عن حصته
        choices = empty if len(order) - index <= len(empty) else wanted
        target = max(choices, key=lambda i: ratios[i] * len(samples) - len(parts[i]))
        parts[target].extend(group)
    return DatasetSplit(train=parts[0], val=parts[1], test=parts[2])


def _split_by_time(
    groups: list[list[LabeledSample]], ratios: tuple[float, float, float]
) -> DatasetSplit:
    split = DatasetSplit(
        notes=[
            f"عدد المقاطع المصدر {len(groups)} فقط، فقُسّم كل مقطع زمنياً — مقاييس التقييم "
            "ستكون متفائلة. أضف مقاطع أخرى لتقييم موثوق"
        ]
    )
    for group in groups:
        train_end = int(len(group) * ratios[0])
        val_end = train_end + int(len(group) * ratios[1])
        split.train += group[:train_end]
        split.val += group[train_end:val_end]
        split.test += group[val_end:]
    return split


# ============================================
# كتابة بنية YOLOv8
# ============================================
def write_yolo_layout(
    split: DatasetSplit,
    output_dir: Path | str,
    *,
    copy_files: bool = False,
    overwrite: bool = False,
) -> Path:
    """ينشئ بنية مجلدات YOLOv8 ويضع الصور والـ labels فيها.

    Args:
        split: نتيجة `split_samples()`.
        output_dir: المجلد الهدف.
        copy_files: True لنسخ، False لإنشاء symlinks (أوفر للمساحة).
        overwrite: True لحذف المجلد الهدف لو موجود.
    """
    out = Path(output_dir)
    if out.exists():
        if not overwrite:
            raise FileExistsError(f"مجلد الإخراج موجود: {out} — استخدم overwrite=True")
        shutil.rmtree(out)

    names = _output_names([*split.train, *split.val, *split.test])
    for split_name, items in (("train", split.train), ("val", split.val), ("test", split.test)):
        img_dir = out / "images" / split_name
        lbl_dir = out / "labels" / split_name
        img_dir.mkdir(parents=True, exist_ok=True)
        lbl_dir.mkdir(parents=True, exist_ok=True)
        for sample in items:
            name = names[sample]
            _materialize(sample.image, img_dir / (name + sample.image.suffix), copy=copy_files)
            _materialize(sample.label, lbl_dir / (name + LABEL_EXTENSION), copy=copy_files)

    logger.info("كُتبت بنية YOLOv8 في %s (نسخ=%s)", out, copy_files)
    return out


def _output_names(samples: list[LabeledSample]) -> dict[LabeledSample, str]:
    """اسم إخراج فريد لكل عينة: اسمها إن كان فريداً، وإلا مسبوقاً بمجلداتها."""
    repeated = Counter(s.stem.lower() for s in samples)
    taken: set[str] = set()
    out: dict[LabeledSample, str] = {}
    for sample in samples:
        unique = repeated[sample.stem.lower()] == 1
        base = sample.stem if unique else sample.key.replace("/", "__") or sample.stem
        name, n = base, 2
        while name.lower() in taken:  # ويندوز لا يميّز حالة الأحرف
            name, n = f"{base}__{n}", n + 1
        taken.add(name.lower())
        out[sample] = name
    return out


def _materialize(src: Path, dst: Path, *, copy: bool) -> None:
    """ينسخ أو يصنع symlink من src إلى dst."""
    if dst.exists() or dst.is_symlink():
        dst.unlink()
    if copy:
        shutil.copy2(src, dst)
    else:
        try:
            dst.symlink_to(src.resolve())
        except (OSError, NotImplementedError):
            shutil.copy2(src, dst)


# ============================================
# توليد dataset.yaml
# ============================================
def write_dataset_yaml(
    output_dir: Path | str,
    *,
    class_names: dict[int, str] | None = None,
    include_test: bool = True,
) -> Path:
    """يكتب dataset.yaml بصيغة Ultralytics YOLOv8."""
    out = Path(output_dir)
    names = class_names or DETECTION_CLASSES
    yaml_path = out / "dataset.yaml"

    lines = [
        f"path: {out.resolve()}",
        "train: images/train",
        "val: images/val",
    ]
    if include_test:
        lines.append("test: images/test")
    lines.append("")
    lines.append(f"nc: {len(names)}")
    lines.append("names:")
    for cls_id in sorted(names.keys()):
        lines.append(f"  {cls_id}: {names[cls_id]}")

    yaml_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return yaml_path


# ============================================
# الإحصاءات والتحقق
# ============================================
def compute_class_stats(
    samples: Iterable[LabeledSample],
    class_names: dict[int, str] | None = None,
) -> list[ClassStats]:
    """يحسب عدد instances وعدد الصور لكل class."""
    names = class_names or DETECTION_CLASSES
    instances = Counter[int]()
    images = Counter[int]()

    for sample in samples:
        seen_in_image: set[int] = set()
        for cls_id in _read_class_ids(sample.label):
            instances[cls_id] += 1
            seen_in_image.add(cls_id)
        for cls_id in seen_in_image:
            images[cls_id] += 1

    return [
        ClassStats(
            class_id=cls_id,
            class_name=names.get(cls_id, str(cls_id)),
            instances=instances.get(cls_id, 0),
            images=images.get(cls_id, 0),
        )
        for cls_id in sorted(names.keys())
    ]


def _read_class_ids(label_path: Path) -> list[int]:
    """يقرأ معرفات الـ classes من ملف YOLO label."""
    try:
        lines = label_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    ids: list[int] = []
    for line in lines:
        parts = line.strip().split()
        if not parts:
            continue
        try:
            ids.append(int(parts[0]))
        except ValueError:
            continue
    return ids


def validate_dataset(
    split: DatasetSplit,
    stats: list[ClassStats],
    *,
    min_per_class: int = 100,
    min_val_ratio: float = 0.05,
) -> DatasetReport:
    """يجمع تقريراً شاملاً مع تشخيص المشاكل."""
    issues: list[str] = list(split.notes)

    for cs in stats:
        if cs.instances < min_per_class:
            issues.append(
                f"الـ class '{cs.class_name}' لديه {cs.instances} instance فقط "
                f"(الحد الأدنى {min_per_class})"
            )

    if split.total > 0:
        val_ratio = len(split.val) / split.total
        if val_ratio < min_val_ratio:
            issues.append(f"نسبة val ({val_ratio:.1%}) أقل من الحد الأدنى ({min_val_ratio:.1%})")

    if not split.train:
        issues.append("لا توجد عينات في train")
    if not split.val:
        issues.append("لا توجد عينات في val")

    return DatasetReport(
        total_samples=split.total,
        train_count=len(split.train),
        val_count=len(split.val),
        test_count=len(split.test),
        per_class=stats,
        issues=issues,
    )


# ============================================
# واجهة الخدمة الشاملة
# ============================================
class DatasetService:
    """خدمة تجهيز الـ dataset من CVAT export إلى YOLOv8."""

    def __init__(self, *, class_names: dict[int, str] | None = None) -> None:
        self._class_names = class_names or DETECTION_CLASSES

    def prepare(
        self,
        source_dir: Path | str,
        output_dir: Path | str,
        *,
        ratios: tuple[float, float, float] = (0.7, 0.2, 0.1),
        seed: int = 42,
        copy_files: bool = False,
        overwrite: bool = True,
        min_per_class: int = 100,
    ) -> DatasetReport:
        """ينفّذ المسار الكامل: جمع → تقسيم → كتابة → yaml → تقرير."""
        samples, unpaired = scan_source(source_dir)
        if not samples:
            raise ValueError(f"لم تُعثر على أي عينات في {source_dir}")

        split = split_samples(samples, ratios, seed=seed)
        write_yolo_layout(split, output_dir, copy_files=copy_files, overwrite=overwrite)
        write_dataset_yaml(output_dir, class_names=self._class_names, include_test=bool(split.test))

        stats = compute_class_stats(samples, self._class_names)
        report = validate_dataset(split, stats, min_per_class=min_per_class)
        if unpaired:
            examples = "، ".join(p.name for p in unpaired[:3])
            report.issues.append(f"تُخطّي {len(unpaired)} ملفاً بلا زوج (صورة/تصنيف): {examples}")
        return report


__all__ = [
    "ClassStats",
    "DatasetReport",
    "DatasetService",
    "DatasetSplit",
    "LabeledSample",
    "collect_samples",
    "scan_source",
    "compute_class_stats",
    "split_samples",
    "validate_dataset",
    "write_dataset_yaml",
    "write_yolo_layout",
]


# يُستخدم لاحقاً في trainer للتحقق من أن الفيديوهات الأصلية ما زالت موجودة
def known_video_extensions() -> tuple[str, ...]:
    return SUPPORTED_VIDEO_EXTENSIONS

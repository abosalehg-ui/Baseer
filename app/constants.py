"""ثوابت التطبيق — أنواع المخالفات وفئات الكشف."""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from typing import Final, TypeVar

# ============================================
# فئات الكشف للموديل (Detection Classes)
# ============================================
DETECTION_CLASSES: Final[dict[int, str]] = {
    0: "vehicle",
    1: "motorcycle",
    2: "person",
    3: "traffic_light_red",
    4: "traffic_light_yellow",
    5: "traffic_light_green",
    6: "helmet",
    7: "license_plate",
    8: "crosswalk",
    9: "lane_line_solid",
    10: "lane_line_dashed",
    11: "stop_line",
    12: "no_parking_sign",
}

CLASS_NAME_TO_ID: Final[dict[str, int]] = {v: k for k, v in DETECTION_CLASSES.items()}

# ترجمة أسماء النماذج الجاهزة (COCO) إلى أسماء المشروع. الكواشف تفهم أسماء
# `DETECTION_CLASSES` وحدها. `traffic light` غير مُترجَم عمداً: COCO لا يميّز لونه.
MODEL_CLASS_ALIASES: Final[dict[str, str]] = {
    "car": "vehicle",
    "truck": "vehicle",
    "bus": "vehicle",
}


def canonical_class_name(name: str) -> str:
    """اسم الفئة كما يفهمه المشروع؛ الاسم غير المعروف يعود كما هو."""
    return MODEL_CLASS_ALIASES.get(name, name)


# ============================================
# أنواع المخالفات
# ============================================
class ViolationType(str, Enum):
    """أنواع المخالفات المدعومة."""

    RED_LIGHT_RUNNING = "red_light_running"
    WRONG_DIRECTION = "wrong_direction"
    NO_HELMET = "no_helmet"
    ILLEGAL_PARKING = "illegal_parking"
    ILLEGAL_OVERTAKING = "illegal_overtaking"
    SPEEDING = "speeding"
    LANE_KEEPING = "lane_keeping"
    HIGH_BEAM_MISUSE = "high_beam_misuse"
    UNSAFE_FOLLOWING = "unsafe_following"
    MANUAL_OTHER = "manual_other"


VIOLATION_ARABIC_NAMES: Final[dict[ViolationType, str]] = {
    ViolationType.RED_LIGHT_RUNNING: "قطع الإشارة الحمراء",
    ViolationType.WRONG_DIRECTION: "السير بالاتجاه المعاكس",
    ViolationType.NO_HELMET: "عدم لبس الخوذة",
    ViolationType.ILLEGAL_PARKING: "الوقوف الخاطئ",
    ViolationType.ILLEGAL_OVERTAKING: "التجاوز الخاطئ",
    ViolationType.SPEEDING: "السرعة الزائدة",
    ViolationType.LANE_KEEPING: "عدم الالتزام بالمسار",
    ViolationType.HIGH_BEAM_MISUSE: "إساءة استخدام أنوار التلاقي",
    ViolationType.UNSAFE_FOLLOWING: "عدم ترك مسافة آمنة",
    ViolationType.MANUAL_OTHER: "مخالفة يدوية أخرى",
}


# ============================================
# مصدر المخالفة (تلقائي أو يدوي)
# ============================================
class ViolationSource(str, Enum):
    """مصدر إنشاء المخالفة."""

    AUTO = "auto"
    MANUAL = "manual"


VIOLATION_SOURCE_ARABIC_NAMES: Final[dict[ViolationSource, str]] = {
    ViolationSource.AUTO: "تلقائي",
    ViolationSource.MANUAL: "يدوي",
}


# ============================================
# مصادر المقاطع
# ============================================
class SourceType(str, Enum):
    """مصادر المقاطع المدعومة."""

    DASHCAM = "dashcam"
    CCTV = "cctv"
    SOCIAL = "social"
    OTHER = "other"


SOURCE_ARABIC_NAMES: Final[dict[SourceType, str]] = {
    SourceType.DASHCAM: "كاميرا داشبورد",
    SourceType.CCTV: "كاميرا مراقبة ثابتة",
    SourceType.SOCIAL: "سوشل ميديا",
    SourceType.OTHER: "أخرى",
}


# ============================================
# حالات معالجة الفيديو
# ============================================
class VideoStatus(str, Enum):
    """حالات معالجة المقطع."""

    IMPORTED = "imported"
    PRELABELED = "prelabeled"
    REVIEWED = "reviewed"
    ANALYZED = "analyzed"


VIDEO_STATUS_ARABIC_NAMES: Final[dict[VideoStatus, str]] = {
    VideoStatus.IMPORTED: "مستورد",
    VideoStatus.PRELABELED: "مصنَّف آلياً",
    VideoStatus.REVIEWED: "مُراجَع",
    VideoStatus.ANALYZED: "محلَّل",
}


# ============================================
# حالات مراجعة المخالفات
# ============================================
class ReviewStatus(str, Enum):
    """حالة مراجعة المخالفة."""

    PENDING = "pending"
    CONFIRMED = "confirmed"
    FALSE_POSITIVE = "false_positive"
    UNCERTAIN = "uncertain"


REVIEW_STATUS_ARABIC_NAMES: Final[dict[ReviewStatus, str]] = {
    ReviewStatus.PENDING: "بانتظار المراجعة",
    ReviewStatus.CONFIRMED: "مؤكَّدة",
    ReviewStatus.FALSE_POSITIVE: "إيجابية كاذبة",
    ReviewStatus.UNCERTAIN: "غير مؤكدة",
}


# ============================================
# أنواع المناطق (Zones)
# ============================================
ZONE_TYPE_ARABIC_NAMES: Final[dict[str, str]] = {
    "stop_line": "خط توقف",
    "no_parking": "ممنوع الوقوف",
    "lane_line_solid": "خط مسار متصل",
    "lane_line_dashed": "خط مسار متقطع",
    "lane_direction": "اتجاه السير",
}


# ============================================
# أسماء عربية لقيم قادمة من القاعدة
# ============================================
_E = TypeVar("_E", bound=Enum)


def _arabic_name(names: Mapping[_E, str], enum_type: type[_E], value: str | None) -> str:
    """الاسم العربي لقيمة مخزَّنة، أو القيمة نفسها إن كانت غير معروفة."""
    if not value:
        return "—"
    try:
        return names[enum_type(value)]
    except (KeyError, ValueError):
        return value


def violation_type_name(value: str | None) -> str:
    return _arabic_name(VIOLATION_ARABIC_NAMES, ViolationType, value)


def source_type_name(value: str | None) -> str:
    return _arabic_name(SOURCE_ARABIC_NAMES, SourceType, value)


def video_status_name(value: str | None) -> str:
    return _arabic_name(VIDEO_STATUS_ARABIC_NAMES, VideoStatus, value)


def review_status_name(value: str | None) -> str:
    return _arabic_name(REVIEW_STATUS_ARABIC_NAMES, ReviewStatus, value)


# ============================================
# امتدادات الفيديو المدعومة
# ============================================
SUPPORTED_VIDEO_EXTENSIONS: Final[tuple[str, ...]] = (
    ".mp4",
    ".mkv",
    ".mov",
    ".avi",
    ".webm",
    ".m4v",
    ".flv",
)


# ============================================
# عتبات افتراضية
# ============================================
DEFAULT_CONFIDENCE_THRESHOLD: Final[float] = 0.25
DEFAULT_IOU_THRESHOLD: Final[float] = 0.45
DEFAULT_FRAME_SAMPLE_RATE: Final[int] = 1
DEFAULT_THUMBNAIL_WIDTH: Final[int] = 320
LONG_VIDEO_THRESHOLD_SEC: Final[int] = 600

"""إسقاط ما يعرّف بالأشخاص من الدراسات المُصدَّرة.

ثلاثة حقول تعرّف بصاحبها: رقم اللوحة (يصير رمزاً مستعاراً ثابتاً)، واسم ملف المقطع
(كثيراً ما يحوي مكاناً أو تاريخاً أو اسماً)، والملاحظات (نص حرّ يكتبه المراجع).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
from dataclasses import replace
from typing import Any

from app.core.dashboard import ViolationRow
from app.utils.arabic_utils import normalize_arabic

logger = logging.getLogger(__name__)

# ملح ثابت للتجهيل داخل الدراسة الواحدة: يجعل نفس اللوحة تُعطي نفس الرمز
# (فتبقى التحليلات «كم مخالفة لنفس المركبة؟» ممكنة) دون كشف الرقم نفسه.
_DEFAULT_SALT_ENV = "BASEER_ANON_SALT"
_DEFAULT_SALT_FALLBACK = "baseer-default-salt"


def anonymization_salt() -> str:
    """الملح المستخدم في تجهيل اللوحات — من البيئة ثم من الإعدادات."""
    env_value = os.environ.get(_DEFAULT_SALT_ENV)
    if env_value:
        return env_value
    try:
        from app.config import DEFAULT_ANON_SALT, get_settings

        salt = get_settings().anon_salt
        if salt == DEFAULT_ANON_SALT:
            logger.warning(
                "التجهيل يستعمل الملح الافتراضي المنشور — الرموز المُصدَّرة قابلة "
                "للعكس بجدول أقواس. شغّل التطبيق مرة ليولّد ملحاً خاصاً، أو عيّن "
                "BASEER_ANON_SALT بقيمة عشوائية."
            )
        return salt
    except Exception:  # noqa: BLE001 - لا نُسقط التصدير على إعدادات معطوبة
        return _DEFAULT_SALT_FALLBACK


def pseudonymize_plate(plate: str | None, *, salt: str | None = None) -> str | None:
    """يحوّل رقم لوحة إلى رمز مستعار ثابت لا يمكن عكسه.

    الدراسة الإحصائية (توزيع المخالفات على الأنواع والساعات) **لا تحتاج أرقام
    اللوحات أصلاً**، بينما تصديرها يجعل ملف CSV سجلاً شخصياً كاملاً يربط مركبات
    محدَّدة بأوقات ومواقع. الرمز المستعار يحفظ قابلية التجميع ويُسقط الهوية.

    **HMAC بمفتاح سرّي، لا هاش عادي**: `sha256("salt::plate")` قابل للعكس تماماً
    متى عُرف الملح، لأن فضاء اللوحة السعودية (3–4 أرقام + 2–4 حروف من 17) لا
    يتجاوز ≈10⁷–10⁸ احتمالاً — يُعدّ بالكامل على لابتوب في ثوانٍ. الأمان هنا
    يقوم على **سرّية المفتاح** لا على صعوبة الدالة، ولهذا يولّد
    `config.ensure_anon_salt()` ملحاً عشوائياً خاصاً بكل تثبيت؛ ومع الملح
    الافتراضي المنشور يبقى العكس ممكناً (تُحذّر الواجهة قبل التصدير).
    """
    if not plate:
        return None
    key = (salt or anonymization_salt()).encode()
    # `أ ب ج ١٢٣٤` و`ابج 1234` لوحة واحدة، فيجب أن تعطيا رمزاً واحداً
    canonical = "".join(normalize_arabic(plate).split())
    digest = hmac.new(key, canonical.encode(), hashlib.sha256).hexdigest()
    return f"PLATE-{digest[:10].upper()}"


def anonymize_violation_rows(
    violations: list[ViolationRow], *, salt: str | None = None
) -> list[ViolationRow]:
    """ينسخ صفوف المخالفات بلا ما يعرّف بالأشخاص (بلا تعديل الأصل)."""
    return [
        replace(
            v,
            license_plate=pseudonymize_plate(v.license_plate, salt=salt),
            video_filename=f"video_{v.video_id}",
            notes=None,
        )
        for v in violations
    ]


def anonymize_study(study: dict[str, Any], *, salt: str | None = None) -> dict[str, Any]:
    """ينسخ الدراسة بلا ما يعرّف بالأشخاص داخل قائمة المخالفات."""
    out: dict[str, Any] = dict(study)
    out["anonymized"] = True
    out["violations"] = [
        {
            **v,
            "license_plate": pseudonymize_plate(v.get("license_plate"), salt=salt),
            "video_filename": f"video_{v.get('video_id')}",
            "notes": None,
        }
        for v in study.get("violations", [])
    ]
    return out


__all__ = [
    "anonymization_salt",
    "anonymize_study",
    "anonymize_violation_rows",
    "pseudonymize_plate",
]

"""تنسيق القيم للعرض في واجهة من اليمين لليسار."""

from __future__ import annotations

import re

# محارف عزل الاتجاه: بداية (حسب أول حرف / لاتيني) ونهاية
_FIRST_STRONG = "\u2068"
_LEFT_TO_RIGHT = "\u2066"
_END = "\u2069"

# رقم أو كلمة لاتينية مع ما يتصل بها (`3.mp4`، `cam-01`)
_LATIN_RUN = re.compile(r"[A-Za-z0-9](?:[\w.\-]*[A-Za-z0-9])?", re.ASCII)


def isolate(text: str) -> str:
    """يعزل اسم ملف عن اتجاه النص العربي حوله، ويبقي أجزاءه اللاتينية متصلة.

    بدونه يظهر «كاميرا 3.mp4» في الواجهة العربية هكذا: «كاميرا mp4.3».
    للعرض فقط: لا تُخزّن الناتج ولا تقارن به.
    """
    if not text:
        return text
    if not text.isascii():  # نص مختلط: أبقِ كل جزء لاتيني متصلاً
        text = _LATIN_RUN.sub(lambda m: f"{_LEFT_TO_RIGHT}{m.group()}{_END}", text)
    return f"{_FIRST_STRONG}{text}{_END}"


__all__ = ["isolate"]

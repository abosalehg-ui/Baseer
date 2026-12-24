"""تنزيل النماذج الجاهزة (YOLOv8x) إلى models/pretrained/."""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path
from urllib.request import urlopen

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.core.model_integrity import write_sidecar  # noqa: E402

DEFAULT_DEST = PROJECT_ROOT / "models" / "pretrained"


# (url, sha256) لكل نموذج.
# ⚠️ ملفات `.pt` حمولات pickle **تُنفِّذ كوداً عند التحميل**. التحقق من البصمة
# هو ما يحوّل «نزّلنا من رابط HTTPS» إلى ضمان فعلي بأن الملف هو المتوقَّع.
#
# المصدر مستودع Ultralytics الرسمي على Hugging Face عند commit ثابت. البصمتان هما
# ما ينشره المستودع نفسه (LFS sha256)، وطابقهما تنزيل فعلي بتاريخ 2026-12-24.
# بعد التنزيل يُكتب `<model>.sha256` بجوار الملف، ويقارنه `app/core/model_integrity`
# عند **كل** تحميل، فاستبدال الملف على القرص لاحقاً لا يمر بصمت.
#
# لإضافة نموذج: ضع بصمته `None`، ثم شغّل `--print-hashes` (يحفظ `*.unverified` لا
# `.pt`)، وقارن الناتج بما ينشره المصدر قبل تثبيته هنا.
_SOURCE = (
    "https://huggingface.co/Ultralytics/YOLOv8/resolve/27f858f2dc238503a66ce10248cf7ec71a3ded5d"
)
MODELS: dict[str, tuple[str, str | None]] = {
    "yolov8x.pt": (
        f"{_SOURCE}/yolov8x.pt",
        "c4d5a3f000d771762f03fc8b57ebd0aae324aeaefdd6e68492a9c4470f2d1e8b",
    ),
    "yolov8m.pt": (
        f"{_SOURCE}/yolov8m.pt",
        "6c25b0b63b1a433843f06d821a9ac1deb8d5805f74f0f38772c7308c5adc55a5",
    ),
}


class ChecksumMismatchError(RuntimeError):
    """يُرفع عند اختلاف بصمة الملف المُنزَّل عن المتوقَّعة."""


class UnverifiedModelError(RuntimeError):
    """يُرفع عند محاولة تنزيل/استخدام نموذج بلا بصمة مثبَّتة."""


def download(
    url: str,
    dest: Path,
    *,
    expected_sha256: str | None = None,
    chunk: int = 1 << 20,
    allow_unverified: bool = False,
) -> str:
    """ينزّل ملفاً ويتحقق من بصمته. يُرجع البصمة المحسوبة.

    يُنزَّل إلى ملف مؤقت أولاً: ملف نصفه منزَّل أو فاشل التحقق يجب ألا يبقى
    باسمه النهائي حيث يلتقطه التطبيق لاحقاً كأنه سليم.

    `allow_unverified=True` يسمح بالتنزيل بلا بصمة مثبَّتة، ولا يكتب ملف بصمة
    مجاوراً. يستخدمه `--print-hashes` (باسم `*.unverified`) و`--allow-unverified`.
    """
    if not url.lower().startswith("https://"):
        raise ValueError(f"روابط النماذج يجب أن تكون HTTPS: {url}")
    if expected_sha256 is None and not allow_unverified:
        raise UnverifiedModelError(
            f"لا توجد بصمة مثبَّتة لـ{dest.name}. ملفات .pt تُنفِّذ كوداً عند التحميل، "
            "فلا نُنزّلها بلا تحقق.\n"
            "  1) شغّل: python scripts/download_models.py --print-hashes\n"
            "  2) قارن القيم بما ينشره مصدر النموذج، ثم ثبّتها في MODELS\n"
            "  3) أعد التشغيل عادةً — سيتحقق تلقائياً ويكتب <model>.sha256 بجواره"
        )

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"➜ تنزيل {url}")
    sha = hashlib.sha256()
    try:
        with urlopen(url) as response, tmp.open("wb") as fp:  # noqa: S310
            total = int(response.headers.get("content-length", 0) or 0)
            downloaded = 0
            while True:
                buf = response.read(chunk)
                if not buf:
                    break
                fp.write(buf)
                sha.update(buf)
                downloaded += len(buf)
                if total:
                    pct = 100 * downloaded / total
                    print(
                        f"  {downloaded / 1e6:8.1f} م.ب / {total / 1e6:.1f} م.ب  ({pct:5.1f}%)",
                        end="\r",
                    )

        digest = sha.hexdigest()
        if expected_sha256 is not None and digest.lower() != expected_sha256.lower():
            raise ChecksumMismatchError(
                f"بصمة {dest.name} لا تطابق المتوقَّع.\n"
                f"  المتوقَّع: {expected_sha256}\n"
                f"  المحسوب: {digest}\n"
                "لا تستخدم هذا الملف — قد يكون تالفاً أو مُستبدَلاً."
            )
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)

    print(f"\n✔ حُفظ في {dest}")
    if expected_sha256 is None:
        print(f"  SHA256: {digest}  (لا يوجد تحقق — أضف البصمة إلى MODELS)")
    else:
        print(f"  SHA256 ✔ مطابقة: {digest[:16]}...")
        # بصمة مجاورة يقارنها التطبيق عند كل تحميل — لا عند التنزيل فقط
        sidecar = write_sidecar(dest, digest)
        print(f"  بصمة مجاورة: {sidecar.name}")
    return digest


def verify_existing(dest: Path, expected_sha256: str | None) -> bool:
    """يتحقق من ملف موجود مسبقاً بدل تخطيه بلا نظر.

    التخطي على أساس «الملف موجود» كان يعني أن ملفاً استُبدل على القرص بعد
    التنزيل لا يُعاد التحقق منه **أبداً**.
    """
    if expected_sha256 is None:
        print(f"⤳ موجود مسبقاً بلا بصمة مثبَّتة: {dest} — لا يمكن التحقق")
        return False
    actual = hashlib.sha256(dest.read_bytes()).hexdigest()
    if actual.lower() != expected_sha256.lower():
        print(
            f"✗ الملف الموجود {dest.name} لا يطابق البصمة المثبَّتة — "
            "استُبدل أو تلف. أعد التنزيل بـ--force",
            file=sys.stderr,
        )
        return False
    write_sidecar(dest, actual)
    print(f"✔ الملف الموجود {dest.name} مطابق للبصمة المثبَّتة")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="تنزيل نماذج YOLO الجاهزة")
    parser.add_argument(
        "--dest",
        type=Path,
        default=DEFAULT_DEST,
        help=f"مجلد التنزيل (افتراضي: {DEFAULT_DEST})",
    )
    parser.add_argument(
        "--models",
        nargs="*",
        default=list(MODELS.keys()),
        choices=list(MODELS.keys()),
        help="النماذج المراد تنزيلها",
    )
    parser.add_argument(
        "--print-hashes",
        action="store_true",
        help="ينزّل إلى *.unverified ويطبع البصمات لمراجعتها وتثبيتها في MODELS",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="يُعيد التنزيل حتى لو كان الملف موجوداً",
    )
    parser.add_argument(
        "--allow-unverified",
        action="store_true",
        help="ينزّل بلا بصمة مثبَّتة (غير مستحسن — ملفات .pt تُنفِّذ كوداً عند التحميل)",
    )
    args = parser.parse_args()

    digests: dict[str, str] = {}
    exit_code = 0
    for name in args.models:
        dest = args.dest / name
        url, expected = MODELS[name]
        if args.print_hashes:
            # اسم لا يلتقطه التطبيق: ملف لم تُراجَع بصمته لا يجوز أن يُحمَّل بالخطأ
            dest = dest.with_name(f"{name}.unverified")
        elif dest.exists() and not args.force:
            if not verify_existing(dest, expected):
                exit_code = max(exit_code, 3)
            continue
        try:
            digests[name] = download(
                url,
                dest,
                expected_sha256=None if args.print_hashes else expected,
                allow_unverified=args.print_hashes or args.allow_unverified,
            )
        except ChecksumMismatchError as exc:
            print(f"✗ {exc}", file=sys.stderr)
            return 2
        except UnverifiedModelError as exc:
            print(f"✗ {exc}", file=sys.stderr)
            return 4
        except Exception as exc:  # noqa: BLE001
            print(f"✗ فشل تنزيل {name}: {exc}", file=sys.stderr)
            return 1

    if args.print_hashes and digests:
        print("\n# انسخ هذه القيم إلى MODELS في هذا الملف:")
        for name, digest in digests.items():
            print(f'#   "{name}": (..., "{digest}"),')
    return exit_code


if __name__ == "__main__":
    sys.exit(main())

"""نقطة دخول التطبيق."""

from __future__ import annotations

import html
import logging
import shutil
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

import duckdb
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication, QMessageBox

from app import __app_name_en__
from app.config import (
    ensure_anon_salt,
    ensure_directories,
    get_settings,
    restrict_permissions,
)
from app.core.db import get_database
from app.ui.main_window import MainWindow
from app.ui.theme import apply_theme


def _configure_logging() -> None:
    """يُهيّئ سجلات التشغيل (stdout + ملف دوّار)."""
    settings = get_settings()
    settings.log_file.parent.mkdir(parents=True, exist_ok=True)

    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    fmt = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"
    formatter = logging.Formatter(fmt)

    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()

    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(formatter)
    root.addHandler(stream)

    file_handler = RotatingFileHandler(
        settings.log_file, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)


def main() -> int:
    """يُشغّل التطبيق."""
    logger = logging.getLogger(__name__)

    # ⚠️ ترتيب مقصود: `QApplication` **قبل** أي تهيئة قد تفشل (سجل، قاعدة، نافذة)،
    # حتى يظهر سبب الفشل في رسالة. بناء PyInstaller بـ`console=False` لا stdout له.
    app = QApplication(sys.argv)
    app.setApplicationName(__app_name_en__)
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)

    try:
        _configure_logging()
        settings = get_settings()
        ensure_directories(settings)
        # ملح تجهيل خاص بهذا التثبيت: مع الملح الافتراضي المنشور تكون رموز
        # اللوحات المُصدَّرة قابلة للعكس بجدول أقواس (فضاء اللوحة ≈10⁷).
        ensure_anon_salt(settings)
        settings = get_settings()
        logger.info("بدء تشغيل بَصير — مسار البيانات: %s", settings.data_dir)

        db = get_database(settings)
        restrict_permissions(settings.db_path)  # ملف جديد عند أول تشغيل
        logger.info("قاعدة البيانات جاهزة في %s — الجداول: %s", db.path, db.list_tables())

        # الثيم يُطبَّق مرة واحدة على مستوى التطبيق من `BASEER_UI_THEME`
        palette = apply_theme(app, settings.ui_theme)
        logger.info("الثيم المُطبَّق: %s", palette.name)

        icon = _load_app_icon()
        if not icon.isNull():
            app.setWindowIcon(icon)

        if db.wal_backup is not None:
            _warn_about_wal_recovery(db.wal_backup)
        _warn_if_ffmpeg_missing(logger)

        window = MainWindow()
        if not icon.isNull():
            window.setWindowIcon(icon)
        window.show()
    except Exception as exc:  # noqa: BLE001
        logger.exception("فشل تهيئة التطبيق")
        _show_startup_error(exc)
        return 1
    return app.exec()


def _warn_about_wal_recovery(backup: Path) -> None:
    """يُعلم المستخدم أن آخر ما كتبه قد لا يكون في القاعدة."""
    QMessageBox.warning(
        None,
        "استُعيدت القاعدة بعد إغلاق غير سليم",
        "<b>ملف السجل المؤقت للقاعدة تالف، ففُتحت القاعدة بدونه.</b><br><br>"
        "قد تنقصها آخر التغييرات قبل الإغلاق (مراجعات أو استيراد أو تحليل). "
        "راجع آخر ما عملت عليه وأعده إن لزم.<br><br>"
        f"حُفظ الملف التالف في:<br><code>{html.escape(str(backup))}</code>",
    )


def _show_startup_error(exc: Exception) -> None:
    """يعرض سبب فشل الإقلاع في نافذة — لا في stdout الذي قد لا يوجد."""
    settings_hint = ""
    if isinstance(exc, OSError | duckdb.IOException):
        settings_hint = (
            "<br><br><b>أسباب شائعة:</b><br>"
            "• نسخة أخرى من بَصير تعمل وتحتفظ بقفل القاعدة<br>"
            "• لا توجد صلاحية كتابة في مجلد البيانات<br>"
            "• القرص ممتلئ"
        )
    QMessageBox.critical(
        None,
        "تعذّر تشغيل بَصير",
        "<b>فشلت تهيئة التطبيق.</b><br><br>"
        f"<code>{html.escape(str(exc))}</code>"
        f"{settings_hint}<br><br>"
        "التفاصيل الكاملة في ملف السجل.",
    )


def _load_app_icon() -> QIcon:
    """يحمّل أيقونة التطبيق — يدعم التشغيل المباشر وتشغيل PyInstaller الـbundle."""
    candidates: list[Path] = []
    # bundle PyInstaller يضع الملفات في sys._MEIPASS
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / "icon.ico")
        candidates.append(Path(meipass) / "assets" / "icon.png")
    # التشغيل المباشر من المستودع
    repo_assets = Path(__file__).resolve().parent.parent / "assets"
    candidates.append(repo_assets / "icon.ico")
    candidates.append(repo_assets / "icon.png")
    for path in candidates:
        if path.exists():
            return QIcon(str(path))
    return QIcon()


def _warn_if_ffmpeg_missing(logger: logging.Logger) -> None:
    """يحذّر المستخدم عند بدء التطبيق لو ffmpeg/ffprobe غير موجود."""
    missing = [name for name in ("ffmpeg", "ffprobe") if shutil.which(name) is None]
    if not missing:
        return
    logger.warning("FFmpeg غير موجود في PATH: %s", missing)
    QMessageBox.warning(
        None,
        "FFmpeg غير مثبَّت",
        "<b>تحذير:</b> لم يُعثر على "
        f"<code>{' و '.join(missing)}</code> في PATH.<br><br>"
        "استيراد الفيديوهات وتوليد الـ thumbnails سيفشل بدونه.<br><br>"
        "<b>طريقة التثبيت السريعة (PowerShell):</b><br>"
        "<code>winget install --id Gyan.FFmpeg</code><br><br>"
        "بعد التثبيت، أعد فتح PowerShell وشغّل التطبيق من جديد.",
    )


if __name__ == "__main__":
    sys.exit(main())

# المعمارية

تطبيق بَصير مبني على أربع طبقات منفصلة:

## 1. طبقة الواجهة (UI Layer)
- `app/ui/main_window.py` — النافذة الرئيسية مع خمسة تبويبات **تُبنى كسولاً**
  (كل تبويب يُنشأ عند أول فتح، لا كلها عند الإقلاع)
- `app/ui/theme.py` — نظام التصميم: لوحتا ألوان (فاتح/داكن) + QSS واحد. لا
  ألوان hex مكتوبة داخل الـviews
- `app/ui/widgets/` — مكونات قابلة لإعادة الاستخدام (مشغل فيديو، شبكة thumbnails، رسوم بيانية)
- مكتوبة بـ PyQt6 بدعم RTL كامل
- **لا تحتوي على أي منطق تجاري ولا SQL خام** — تستدعي Core Services فقط.
  الوصول إلى `Service._db` من الواجهة **ممنوع**

## 2. طبقة الخدمات الأساسية (Core Services)
- `app/core/db.py` — DuckDB connection + queries
- `app/core/library.py` — استيراد المقاطع وفهرستها (المرحلة 2)
- `app/core/annotator.py` — جسر CVAT (المرحلة 3-4)
- `app/core/trainer.py` — تدريب YOLO (المرحلة 5-6)
- `app/core/inference.py` — تشغيل YOLO + ByteTrack، بتقدّم وإيقاف داخل المقطع
- `app/core/analyzer.py` — حفظ الكشوفات وفئات النموذج (`analysis_runs`) واستخراج المخالفات
- `app/core/readiness.py` — ما ينقص كل كاشف في كل مقطع: فئة في النموذج، منطقة، معايرة
- `app/core/violations.py` — أنواع محرك المخالفات (Zone/Track/Candidate) ومساعداته
- `app/core/detectors/` — الكواشف التسعة، كل كاشف في ملف مستقل
- `app/core/rules.py` — الـpipeline: يُشغّل الكواشف ويُرجع النتائج **والإخفاقات**
- `app/core/exporter.py` — تصدير JSON/CSV/Excel، و`pdf_report.py` لتقرير PDF،
  و`anonymizer.py` للتجهيل
- **لا تستورد من PyQt6** — مستقلة تماماً عن الواجهة

## 3. طبقة العمال (Workers)
- `app/workers/` — كل عملية ثقيلة تجري في `QThread` منفصل
- التواصل مع الـ UI عبر `pyqtSignal`/`pyqtSlot`
- `task_worker.py` لأي عملية واحدة بلا تقدّم (تقييم، تجهيز dataset، تصدير CVAT)
- الخروج أثناء عمل: يُطلب الإيقاف وتُنتظر مهلة، ثم يُسأل المستخدم

## 4. طبقة التخزين (Storage)
- `data/results.duckdb` — قاعدة البيانات الرئيسية
- `data/videos/` — المقاطع المستوردة (أو symlinks)
- `data/thumbnails/`, `data/frames/`, `data/annotations/` — أصول مساعدة

## أسماء الفئات
الكواشف تتعامل مع أسماء `DETECTION_CLASSES` وحدها. أسماء النموذج الجاهز (COCO)
تُحوَّل عند الحفظ عبر `constants.canonical_class_name()` (مثل `car` ← `vehicle`).
وكل كاشف يعلن `required_classes`، فلا يعمل على مقطع حلّله نموذج لا يعرفها.
`tests/test_model_contract.py` يحرس هذا الاتفاق.

## القرارات المفتاحية
- **DuckDB** بدلاً من SQLite/PostgreSQL: تحليلي سريع، لا يحتاج سيرفر، يقرأ Parquet مباشرة.
- **YOLOv8/v11** بدلاً من Detectron2: fine-tuning أسهل، أداء ممتاز على RTX 4070.
- **CVAT محلي** عبر Docker بدلاً من Roboflow السحابية: 100% محلي، تحكم كامل.
- **PaddleOCR** بدلاً من Tesseract: أداء أفضل على العربية ولوحات السيارات.

## قواعد صارمة (مفروضة آلياً)

هذه القواعد **يفرضها CI** عبر `scripts/check_structure.py` — ليست توصيات.
حدودها تختلف بين الطبقات عن قصد: بناء الواجهة تصريحي بطبيعته وتقطيعه لمجرد
الرقم يُنتج دوالّ بلا معنى، بينما طول الدالة في `core/` مؤشر حقيقي على تعدد
المسؤوليات.

| الطبقة | أقصى أسطر ملف | أقصى أسطر دالة |
|--------|---------------|----------------|
| `app/core` | 560 | 95 |
| `app/utils` | 400 | 60 |
| `app/ui` | 520 | 110 |
| `app/workers` | 300 | 60 |

قواعد إضافية:
- **لا I/O ثقيل في main thread**: العمليات الطويلة في `QThread` عبر
  `app/workers/runner.py`، وقراءة الصور المصغّرة في `QThreadPool`، والتبويبات
  تُبنى عند أول فتح.
- **لا SQL خام خارج `app/core`** — الواجهة تستدعي توابع الخدمات.
- **كل ميزة في `core/` لها unit test**، والمسار الكامل يحرسه اختبار قبول
  (`tests/test_e2e_pipeline.py`).
- **كل كتابة على البيانات الحساسة تمرّ بمعاملة** (`Database.transaction()`)
  وتُسجَّل في `audit_log` حين تكون قابلة للمراجعة البشرية.

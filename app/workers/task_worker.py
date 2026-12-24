"""عامل عام لعملية واحدة طويلة بلا تقدّم مقيس (تقييم نموذج، تجهيز dataset، تصدير CVAT)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PyQt6.QtCore import QObject, pyqtSignal

logger = logging.getLogger(__name__)


class TaskWorker(QObject):
    """يُنفّذ `task()` في thread منفصل ويُرسل ناتجها.

    بلا `cancel()` عمداً: العملية نداء واحد لا يتجزأ، والخروج أثناءها يمرّ على
    سؤال المستخدم في `MainWindow.closeEvent`.
    """

    finished = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, task: Callable[[], Any]) -> None:
        super().__init__()
        self._task = task

    def run(self) -> None:
        try:
            result = self._task()
        except Exception as exc:  # noqa: BLE001
            logger.exception("فشلت العملية الخلفية")
            self.failed.emit(str(exc) or exc.__class__.__name__)
            return
        self.finished.emit(result)


__all__ = ["TaskWorker"]

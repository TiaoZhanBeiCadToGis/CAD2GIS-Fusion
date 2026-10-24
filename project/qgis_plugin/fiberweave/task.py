"""QgsTask wrapper for the process-isolated conversion backend."""

from __future__ import annotations

from qgis.PyQt.QtCore import pyqtSignal
from qgis.core import QgsTask

from .adapter import PluginConversionRequest, WorkerBackend, WorkerCancelled


_STAGE_PROGRESS = {
    "层1": 8.0,
    "层2": 18.0,
    "层3": 35.0,
    "层4": 62.0,
    "层5": 76.0,
    "层6": 90.0,
    "层7": 96.0,
}


class ConversionTask(QgsTask):
    message = pyqtSignal(str)
    result_ready = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, request: PluginConversionRequest):
        super().__init__("FiberWeave CAD2GIS 转换", QgsTask.CanCancel)
        self.request = request
        self.result = None
        self.error = None

    def _progress(self, message: str) -> None:
        self.message.emit(message)
        for token, progress in _STAGE_PROGRESS.items():
            if token in message:
                self.setProgress(progress)
                break

    def run(self) -> bool:
        try:
            self.result = WorkerBackend().run(
                self.request,
                on_progress=self._progress,
                is_cancelled=self.isCanceled,
            )
            self.setProgress(100.0)
            return True
        except WorkerCancelled as ex:
            self.error = str(ex)
            return False
        except Exception as ex:
            self.error = str(ex)
            return False

    def finished(self, success: bool) -> None:
        if success and self.result is not None:
            self.result_ready.emit(self.result)
        else:
            self.failed.emit(self.error or "转换失败")

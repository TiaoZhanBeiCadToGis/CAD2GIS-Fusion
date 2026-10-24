from __future__ import annotations

import json
from qgis.core import (
    QgsProcessingAlgorithm, QgsProcessingException,
    QgsProcessingOutputString, QgsProcessingParameterBoolean,
    QgsProcessingParameterFile, QgsProcessingParameterFolderDestination,
    QgsProcessingParameterString,
)

from ..adapter import PluginConversionRequest, WorkerBackend
from ..bootstrap import resolve_engine_root
from ..runtime import default_worker_python


class FiberWeaveConvertAlgorithm(QgsProcessingAlgorithm):
    INPUT = "INPUT"
    OUTPUT_DIR = "OUTPUT_DIR"
    ENGINE_ROOT = "ENGINE_ROOT"
    PYTHON = "PYTHON"
    SEMANTIC_PROFILE = "SEMANTIC_PROFILE"
    SOURCE_EPSG = "SOURCE_EPSG"
    TARGET_EPSG = "TARGET_EPSG"
    ENABLE_LLM = "ENABLE_LLM"
    RESULT_JSON = "RESULT_JSON"

    def name(self):
        return "convert_telecom_cad"

    def displayName(self):
        return "通信 CAD → 八图层 GIS（证据可追溯）"

    def group(self):
        return "数据融合"

    def groupId(self):
        return "data_fusion"

    def createInstance(self):
        return FiberWeaveConvertAlgorithm()

    def shortHelpString(self):
        return (
            "调用 FiberWeave 共享语义流水线，把 DWG/DXF 的图形、属性与拓扑关系"
            "迁移为 SITE/BOITE/PTECH/IMB/CABLE/INFRASTRUCTURE/ZPM/ZNRO。"
            "未知 CRS 请留空；算法不会猜测标识、容量或区界。"
        )

    def initAlgorithm(self, config=None):
        try:
            engine_default = str(resolve_engine_root())
        except Exception:
            engine_default = ""
        self.addParameter(QgsProcessingParameterFile(
            self.INPUT, "输入 DWG/DXF"
        ))
        self.addParameter(QgsProcessingParameterFolderDestination(
            self.OUTPUT_DIR, "交付目录"
        ))
        self.addParameter(QgsProcessingParameterString(
            self.ENGINE_ROOT, "CAD2GIS 引擎根目录", defaultValue=engine_default
        ))
        self.addParameter(QgsProcessingParameterString(
            self.PYTHON, "Worker Python", defaultValue=default_worker_python()
        ))
        self.addParameter(QgsProcessingParameterFile(
            self.SEMANTIC_PROFILE, "图纸级语义 profile（可空）",
            extension="yaml;yml", optional=True,
        ))
        self.addParameter(QgsProcessingParameterString(
            self.SOURCE_EPSG, "源 EPSG（未知留空）", optional=True
        ))
        self.addParameter(QgsProcessingParameterString(
            self.TARGET_EPSG, "目标 EPSG（不重投影留空）", optional=True
        ))
        self.addParameter(QgsProcessingParameterBoolean(
            self.ENABLE_LLM, "低置信样本启用 LLM", defaultValue=False
        ))
        self.addOutput(QgsProcessingOutputString(
            self.RESULT_JSON, "转换结果 JSON"
        ))

    @staticmethod
    def _optional_epsg(value: str, label: str):
        value = (value or "").strip()
        if not value:
            return None
        try:
            return int(value)
        except ValueError as ex:
            raise QgsProcessingException(f"{label}必须是整数") from ex

    def processAlgorithm(self, parameters, context, feedback):
        request = PluginConversionRequest(
            input_path=self.parameterAsFile(parameters, self.INPUT, context),
            output_dir=self.parameterAsString(parameters, self.OUTPUT_DIR, context),
            output_format="gpkg",
            engine_root=self.parameterAsString(parameters, self.ENGINE_ROOT, context),
            python_executable=self.parameterAsString(parameters, self.PYTHON, context),
            semantic_profile=(
                self.parameterAsFile(parameters, self.SEMANTIC_PROFILE, context) or None
            ),
            source_epsg=self._optional_epsg(
                self.parameterAsString(parameters, self.SOURCE_EPSG, context), "源 EPSG"
            ),
            target_epsg=self._optional_epsg(
                self.parameterAsString(parameters, self.TARGET_EPSG, context), "目标 EPSG"
            ),
            enable_llm=self.parameterAsBool(parameters, self.ENABLE_LLM, context),
        )
        try:
            result = WorkerBackend().run(
                request,
                on_progress=feedback.pushInfo,
                is_cancelled=feedback.isCanceled,
            )
        except Exception as ex:
            raise QgsProcessingException(str(ex)) from ex
        return {
            self.OUTPUT_DIR: request.output_dir,
            self.RESULT_JSON: json.dumps(result, ensure_ascii=False),
        }

from qgis.core import QgsProcessingProvider

from .algorithm import TraceNetConvertAlgorithm


class TraceNetProvider(QgsProcessingProvider):
    def loadAlgorithms(self):
        self.addAlgorithm(TraceNetConvertAlgorithm())

    def id(self):
        return "tracenet"

    def name(self):
        return "FiberWeave CAD2GIS"

    def longName(self):
        return "FiberWeave - 通信 CAD 语义迁移"

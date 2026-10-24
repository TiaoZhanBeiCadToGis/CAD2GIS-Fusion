from qgis.core import QgsProcessingProvider

from .algorithm import FiberWeaveConvertAlgorithm


class FiberWeaveProvider(QgsProcessingProvider):
    def loadAlgorithms(self):
        self.addAlgorithm(FiberWeaveConvertAlgorithm())

    def id(self):
        return "fiberweave"

    def name(self):
        return "FiberWeave CAD2GIS"

    def longName(self):
        return "FiberWeave - 通信 CAD 语义迁移"

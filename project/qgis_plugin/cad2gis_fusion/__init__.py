"""QGIS plugin factory; QGIS imports this module through classFactory()."""


def classFactory(iface):  # noqa: N802 - QGIS prescribed API
    from cad2gis_fusion.plugin import CAD2GISFusionPlugin

    return CAD2GISFusionPlugin(iface)

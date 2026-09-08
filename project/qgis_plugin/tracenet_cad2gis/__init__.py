"""QGIS entry point for the FiberWeave CAD2GIS plugin."""


def classFactory(iface):
    from .plugin import TraceNetPlugin

    return TraceNetPlugin(iface)

"""QGIS entry point for the FiberWeave CAD2GIS plugin."""


def classFactory(iface):
    from .migration import migrate_settings
    from .plugin import FiberWeavePlugin

    migrate_settings()
    return FiberWeavePlugin(iface)

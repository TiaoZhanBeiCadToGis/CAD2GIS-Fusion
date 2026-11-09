"""QGIS NULL normalization without importing a workspace or the UI."""
def plain(value):
    return None if value is None or getattr(value,'isNull',lambda:False)() else value

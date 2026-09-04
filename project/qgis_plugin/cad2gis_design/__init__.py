"""QGIS entry point. No profile, network or fact-layer changes on import."""
import os
from pathlib import Path
import sys


def classFactory(iface):
    # A copied plugin must explicitly point at the matching project's code.
    root = Path(os.environ.get("CAD2GIS_PROJECT_ROOT", Path(__file__).resolve().parents[2]))
    if not (root / "cad2gis" / "design" / "review.py").is_file():
        raise RuntimeError("请设置 CAD2GIS_PROJECT_ROOT 为本仓库 project 目录后重新加载插件")
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from .plugin import DesignReviewPlugin
    return DesignReviewPlugin(iface)

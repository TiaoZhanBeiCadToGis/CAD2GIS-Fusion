"""Render fixed-corpus junctions with the actual delivered QGIS layer styles.

Run using the QGIS Python launcher. Selectors live in the regression contract;
this audit never changes delivery geometry, symbols, or the saved project.
"""
import argparse
import json
import os
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--delivery-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    from qgis.core import (QgsApplication, QgsProject, QgsCoordinateTransform,
                           QgsMapSettings, QgsRectangle, QgsMapRendererParallelJob)
    from qgis.PyQt.QtCore import QSize
    from qgis.PyQt.QtGui import QColor, QFontDatabase

    app = QgsApplication([], False)
    app.initQgis()
    fonts = Path(os.environ["WINDIR"]) / "Fonts"
    for name in ("arial.ttf", "times.ttf", "msyh.ttc", "segoeui.ttf"):
        if (fonts / name).is_file():
            QFontDatabase.addApplicationFont(str(fonts / name))
    project = QgsProject.instance()
    path = args.delivery_root / "Indonesia/Shape/Gorontalo_Indonesia.qgz"
    assert project.read(str(path.resolve()))
    layers = [node.layer() for node in project.layerTreeRoot().findLayers()
              if node.layer().type() == 0 and node.isVisible()]
    assert len(layers) == 8 and all(layer.isValid() for layer in layers)
    ptech = project.mapLayersByName("PTECH")[0]
    transform = QgsCoordinateTransform(ptech.crs(), project.crs(), project)
    contract = json.loads((Path(__file__).parents[1] / "config/delivery_regression_contract.json").read_text(encoding="utf-8"))
    args.output.mkdir(parents=True, exist_ok=True)
    for case in contract["countries"]["Indonesia"]["invariants"]["model_walk_junctions"]:
        poles = [f for f in ptech.getFeatures() if f["CODE"] == case["via_ptech"]]
        assert len(poles) == 1
        point = transform.transform(poles[0].geometry().asPoint())
        settings = QgsMapSettings()
        settings.setLayers(layers)
        settings.setDestinationCrs(project.crs())
        settings.setTransformContext(project.transformContext())
        settings.setExtent(QgsRectangle(point.x()-22, point.y()-16, point.x()+22, point.y()+30))
        settings.setOutputSize(QSize(1100, 1150))
        settings.setBackgroundColor(QColor("#f6f7f8"))
        renderer = QgsMapRendererParallelJob(settings)
        renderer.start()
        renderer.waitForFinished()
        output = args.output / f"{case['excluded_site']}-source-traces-qgis.png"
        assert renderer.renderedImage().save(str(output.resolve()))
        print(output)
    project.clear()


if __name__ == "__main__":
    main()

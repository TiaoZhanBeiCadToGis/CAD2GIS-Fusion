"""Relocate both complete deliveries, reopen QGZ and verify review transparency."""
import argparse
import json
from pathlib import Path
import shutil
import sys
import zipfile
from xml.etree import ElementTree


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from qgis.core import QgsApplication, QgsProject, QgsMapSettings, QgsMapRendererParallelJob, QgsWkbTypes
    from qgis.gui import QgsMapCanvas
    from qgis.PyQt.QtCore import Qt, QSize
    from qgis.PyQt.QtGui import QColor, QFontDatabase
    from qgis_plugin.tracenet_cad2gis.presenter import load_conversion_review

    app = QgsApplication([], True)
    app.initQgis()
    import os
    fonts = Path(os.environ.get("WINDIR", "")) / "Fonts"
    for name in ("arial.ttf", "times.ttf", "msyh.ttc", "segoeui.ttf"):
        if (fonts / name).is_file(): QFontDatabase.addApplicationFont(str(fonts / name))
    project = QgsProject.instance()
    canvas = QgsMapCanvas()

    class Iface:
        def mapCanvas(self): return canvas

    results = {}
    for country in ("Morocco", "Indonesia"):
        destination = args.output / country
        shutil.copytree(args.source / country, destination, dirs_exist_ok=True)
        qgz = next((destination / "Shape").glob("*.qgz"))
        assert project.read(str(qgz.resolve()))
        business = [layer for layer in project.mapLayers().values() if layer.type() == 0]
        assert len(business) == 8 and all(layer.isValid() for layer in business)
        with zipfile.ZipFile(qgz) as z:
            xml = ElementTree.fromstring(z.read(next(name for name in z.namelist() if name.endswith(".qgs"))))
        sources = [node.findtext("datasource") for node in xml.findall(".//maplayer") if node.get("type") == "vector"]
        assert all(not Path(source).is_absolute() for source in sources)
        canvas.setDestinationCrs(project.crs())
        review = load_conversion_review({"output_dir": str(destination.resolve())}, Iface())
        polygons = [layer for layer in review if layer.geometryType() == QgsWkbTypes.PolygonGeometry]
        assert all(layer.renderer().symbol().symbolLayer(0).brushStyle() == Qt.NoBrush for layer in polygons)
        settings = QgsMapSettings()
        settings.setLayers([node.layer() for node in project.layerTreeRoot().findLayers() if node.isVisible()])
        settings.setDestinationCrs(project.crs())
        settings.setExtent(project.viewSettings().defaultViewExtent())
        settings.setOutputSize(QSize(1800, 1200))
        settings.setBackgroundColor(QColor("#f6f7f8"))
        renderer = QgsMapRendererParallelJob(settings)
        renderer.start()
        renderer.waitForFinished()
        renderer.renderedImage().save(str(args.output / f"{country}-review-visible.png"))
        results[country] = {"valid_business_layers": len(business), "datasources": sources,
                            "review_polygon_count": sum(layer.featureCount() for layer in polygons), "review_fill": "NoBrush",
                            "counts": {layer.name(): layer.featureCount() for layer in business}}
        project.clear()
    (args.output / "result.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print("PASS: relocated QGZ, eight valid layers, transparent review polygons")


if __name__ == "__main__":
    main()

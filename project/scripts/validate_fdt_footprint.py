# -*- coding: utf-8 -*-
"""Render a close FDT view and verify the rack footprint survives in QGIS."""

from __future__ import annotations

import argparse
from pathlib import Path

from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QImage, QPainter
from qgis.core import (
    QgsApplication,
    QgsCoordinateTransform,
    QgsMapRendererCustomPainterJob,
    QgsMapSettings,
    QgsProject,
    QgsRectangle,
    QgsVectorLayer,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--radius", type=float, default=18.0)
    args = parser.parse_args()

    app = QgsApplication([], False)
    app.initQgis()
    project = QgsProject.instance()
    if not project.read(str(args.project.resolve())):
        raise RuntimeError(f"Cannot read {args.project}")
    boite = next(layer for layer in project.mapLayers().values() if layer.name() == "BOITE")
    fdt = next(feature for feature in boite.getFeatures() if str(feature["TYPE"]).upper() == "FDT")
    if not str(fdt["COMMENT"]).startswith("FDT_WKT=POLYGON"):
        raise RuntimeError("FDT footprint WKT is missing")

    transform = QgsCoordinateTransform(boite.crs(), project.crs(), project.transformContext())
    centre = transform.transform(fdt.geometry().asPoint())
    radius = args.radius
    settings = QgsMapSettings()
    settings.setDestinationCrs(project.crs())
    settings.setLayers([
        layer for layer in project.mapLayers().values()
        if isinstance(layer, QgsVectorLayer)
    ])
    settings.setExtent(QgsRectangle(
        centre.x() - radius, centre.y() - radius,
        centre.x() + radius, centre.y() + radius,
    ))
    settings.setOutputSize(QSize(1600, 1200))
    settings.setOutputDpi(144)
    image = QImage(1600, 1200, QImage.Format_ARGB32_Premultiplied)
    image.fill(0xFFEEEEEE)
    painter = QPainter(image)
    job = QgsMapRendererCustomPainterJob(settings, painter)
    job.start()
    job.waitForFinished()
    painter.end()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if not image.save(str(args.output.resolve())):
        raise RuntimeError(f"Cannot write {args.output}")
    print({"fdt": str(fdt["CODE"]), "output": str(args.output.resolve()), "errors": len(job.errors())})
    app.exitQgis()
    return 0 if not job.errors() else 2


if __name__ == "__main__":
    raise SystemExit(main())

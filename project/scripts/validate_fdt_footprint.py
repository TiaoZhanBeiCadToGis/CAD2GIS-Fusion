# -*- coding: utf-8 -*-
"""Render a close FDT view and verify SITE/cable connectivity in QGIS."""

from __future__ import annotations

import argparse
from pathlib import Path

from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QImage, QPainter
from qgis.core import (
    Qgis,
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
    site = next(layer for layer in project.mapLayers().values() if layer.name() == "SITE")
    cable = next(layer for layer in project.mapLayers().values() if layer.name() == "CABLE")
    fdt = next(feature for feature in site.getFeatures() if str(feature["TYPE"]).upper() == "FDT")
    if fdt.geometry().type() != Qgis.GeometryType.Point:
        raise RuntimeError("FDT must be delivered as a SITE point")
    node_ref = str(fdt["CODE"] or "").strip()
    linked = [
        feature for feature in cable.getFeatures()
        if node_ref and node_ref in {str(feature["ORIGINE"] or ""), str(feature["EXTREMITE"] or "")}
    ]
    if not linked:
        raise RuntimeError("FDT SITE has no linked optical cable")
    site_point = fdt.geometry().asPoint()
    for feature in linked:
        vertices = list(feature.geometry().vertices())
        if not vertices or min(vertex.distance(site_point) for vertex in (vertices[0], vertices[-1])) > 1e-8:
            raise RuntimeError("Linked cable does not meet the FDT SITE point")

    transform = QgsCoordinateTransform(site.crs(), project.crs(), project.transformContext())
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
    print({"fdt": str(fdt["CODE"]), "linked_cables": len(linked), "output": str(args.output.resolve()), "errors": len(job.errors())})
    app.exitQgis()
    return 0 if not job.errors() else 2


if __name__ == "__main__":
    raise SystemExit(main())

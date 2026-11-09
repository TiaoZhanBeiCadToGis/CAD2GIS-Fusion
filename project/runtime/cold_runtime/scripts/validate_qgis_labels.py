# -*- coding: utf-8 -*-
"""Render a QGIS project at exact scales and report labels produced by PAL."""

from __future__ import annotations

import argparse
import os
import time
from collections import Counter
from pathlib import Path

# Python 3.8+ does not search PATH for extension-module dependencies.  Mirror
# the delivery builder's Windows/QGIS bootstrap so this validator works under
# the same python-qgis batch launcher.
_QGIS_DLL_HANDLES = []
if os.name == "nt" and hasattr(os, "add_dll_directory"):
    qgis_root = os.environ.get("OSGEO4W_ROOT")
    qgis_prefix = os.environ.get("QGIS_PREFIX_PATH")
    if not qgis_root and qgis_prefix:
        prefix_path = Path(qgis_prefix)
        if len(prefix_path.parents) >= 2:
            qgis_root = str(prefix_path.parents[1])
    if qgis_root:
        root_path = Path(qgis_root)
        for dll_dir in (
            root_path / "bin",
            root_path / "apps" / "qt5" / "bin",
            root_path / "apps" / "qgis-ltr" / "bin",
            root_path / "apps" / "Python312",
        ):
            if dll_dir.is_dir():
                _QGIS_DLL_HANDLES.append(os.add_dll_directory(str(dll_dir)))

from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor, QImage, QPainter
from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsMapRendererCustomPainterJob,
    QgsMapSettings,
    QgsPointXY,
    QgsProject,
    QgsRectangle,
)


def _extent_for_scale(settings: QgsMapSettings, center: QgsPointXY, target: float) -> QgsRectangle:
    # Start with a small geographic window and iteratively rescale it until
    # QgsMapSettings reports the requested denominator.  This also works when
    # the project CRS is geographic and QGIS applies latitude-aware scaling.
    rect = QgsRectangle(center.x() - 0.001, center.y() - 0.001, center.x() + 0.001, center.y() + 0.001)
    for _ in range(8):
        settings.setExtent(rect)
        actual = settings.scale()
        if actual <= 0:
            break
        ratio = target / actual
        half_w = rect.width() * ratio / 2.0
        half_h = rect.height() * ratio / 2.0
        rect = QgsRectangle(center.x() - half_w, center.y() - half_h, center.x() + half_w, center.y() + half_h)
    settings.setExtent(rect)
    return rect


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("project", type=Path)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--scales", type=float, nargs="+", default=[342.0, 171.0])
    parser.add_argument("--longitude", type=float)
    parser.add_argument("--latitude", type=float)
    parser.add_argument(
        "--include-visible-rasters",
        action="store_true",
        help="Include visible XYZ/raster layers to measure end-to-end canvas latency.",
    )
    parser.add_argument(
        "--raster-layer",
        action="append",
        default=[],
        help="Render a named raster even when it is hidden in the saved project.",
    )
    args = parser.parse_args()

    app = QgsApplication([], False)
    app.initQgis()
    project = QgsProject.instance()
    if not project.read(str(args.project.resolve())):
        raise SystemExit(f"cannot read {args.project}")

    vector_layers = [
        layer for layer in project.mapLayers().values()
        if layer.type() == Qgis.LayerType.Vector and layer.isValid()
    ]
    layers = list(vector_layers)
    if args.include_visible_rasters or args.raster_layer:
        visible_ids = {
            node.layerId()
            for node in project.layerTreeRoot().findLayers()
            if node.isVisible()
        }
        layers.extend(
            layer for layer in project.mapLayers().values()
            if layer.type() == Qgis.LayerType.Raster
            and layer.isValid()
            and (
                (args.include_visible_rasters and layer.id() in visible_ids)
                or layer.name() in args.raster_layer
            )
        )
    if args.longitude is not None and args.latitude is not None:
        center = QgsPointXY(args.longitude, args.latitude)
        wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
        if project.crs() != wgs84:
            center = QgsCoordinateTransform(wgs84, project.crs(), project).transform(center)
    else:
        # Test around a real labelled asset, not a hard-coded Morocco point.
        # This makes the validator country/profile independent and ensures a
        # 1:1 window actually contains a semantic object.
        preferred = sorted(
            vector_layers,
            key=lambda layer: (layer.name() != "BOITE", layer.name()),
        )
        center = None
        for layer in preferred:
            feature = next(layer.getFeatures(), None)
            if feature is None or feature.geometry() is None or feature.geometry().isEmpty():
                continue
            center = feature.geometry().centroid().asPoint()
            if layer.crs() != project.crs():
                center = QgsCoordinateTransform(layer.crs(), project.crs(), project).transform(center)
            break
        if center is None:
            extent = project.viewSettings().defaultViewExtent()
            center = extent.center()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    for target in args.scales:
        settings = QgsMapSettings()
        settings.setLayers(layers)
        settings.setDestinationCrs(project.crs())
        settings.setOutputSize(QSize(1600, 1000))
        settings.setOutputDpi(96)
        settings.setBackgroundColor(QColor("#FAFAFA"))
        settings.setFlag(Qgis.MapSettingsFlag.DrawLabeling, True)
        settings.setLabelingEngineSettings(project.labelingEngineSettings())
        extent = _extent_for_scale(settings, center, target)

        image = QImage(settings.outputSize(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(QColor("#FAFAFA"))
        painter = QPainter(image)
        job = QgsMapRendererCustomPainterJob(settings, painter)
        started = time.perf_counter()
        job.start()
        job.waitForFinished()
        elapsed = time.perf_counter() - started
        painter.end()
        out = args.output_dir / f"labels_scale_{int(target)}.png"
        image.save(str(out))

        results = job.takeLabelingResults()
        positions = results.allLabels() if results is not None else []
        # Use PAL's exact rotated label polygons, not axis-aligned text boxes.
        # Touching boundaries are allowed; only positive-area intersections
        # indicate a real semantic-label collision.
        overlap_pairs = []
        placed = [position for position in positions if not position.isUnplaced]
        for left_index, left in enumerate(placed):
            left_geometry = left.labelGeometry
            if left_geometry is None or left_geometry.isEmpty():
                continue
            for right in placed[left_index + 1:]:
                right_geometry = right.labelGeometry
                if right_geometry is None or right_geometry.isEmpty():
                    continue
                if not left_geometry.boundingBoxIntersects(right_geometry):
                    continue
                intersection = left_geometry.intersection(right_geometry)
                if not intersection.isEmpty() and intersection.area() > 1e-12:
                    overlap_pairs.append((left.labelText, right.labelText))
        layer_names = {layer.id(): layer.name() for layer in vector_layers}
        counts = Counter(layer_names.get(pos.layerID, pos.layerID) for pos in positions)
        print({
            "target_scale": target,
            "actual_scale": settings.scale(),
            "label_count": len(positions),
            "label_overlap_count": len(overlap_pairs),
            "label_overlap_examples": overlap_pairs[:5],
            "render_seconds": round(elapsed, 3),
            "render_layers": [layer.name() for layer in layers],
            "by_layer": dict(sorted(counts.items())),
            "extent": [extent.xMinimum(), extent.yMinimum(), extent.xMaximum(), extent.yMaximum()],
            "image": str(out.resolve()),
        })

    app.exitQgis()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

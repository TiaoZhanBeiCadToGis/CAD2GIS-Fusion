# -*- coding: utf-8 -*-
"""Validate counted QGIS legends, including retained zero-count classes."""

from __future__ import annotations

import argparse
import gc
import json
from collections import Counter
from pathlib import Path

from qgis.core import (
    QgsApplication,
    QgsMapSettings,
    QgsProject,
    QgsRenderContext,
)


BUSINESS_LAYERS = {
    "PTECH", "SITE", "IMB", "BOITE", "INFRASTRUCTURE", "CABLE", "ZPM", "ZNRO",
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("project", type=Path, nargs="+")
    args = parser.parse_args()

    app = QgsApplication([], False)
    app.initQgis()
    reports = []
    failed = False
    for project_path in args.project:
        project = QgsProject()
        resolved = project_path.resolve()
        if not project.read(str(resolved)):
            raise SystemExit(f"Cannot read QGIS project: {resolved}")
        settings = QgsMapSettings()
        settings.setDestinationCrs(project.crs())
        context = QgsRenderContext.fromMapSettings(settings)
        layers = []
        point_label_priorities = {}
        for layer in project.mapLayers().values():
            if layer.name() not in BUSINESS_LAYERS:
                continue
            tree_node = project.layerTreeRoot().findLayer(layer.id())
            show_feature_count = bool(
                tree_node.customProperty("showFeatureCount", False)
                if tree_node is not None else False
            )
            renderer = layer.renderer()
            items = [
                item for item in renderer.legendSymbolItems()
                if item.symbol() is not None and item.label().strip()
            ]
            counts = Counter()
            renderer.startRender(context, layer.fields())
            try:
                for feature in layer.getFeatures():
                    for key in renderer.legendKeysForFeature(feature, context):
                        counts[key] += 1
            finally:
                renderer.stopRender(context)
            entries = [
                {
                    "label": item.label(),
                    "display_label": f"{item.label()} [{counts[item.ruleKey()]}]",
                    "rule_key": item.ruleKey(),
                    "matching_features": counts[item.ruleKey()],
                }
                for item in items
            ]
            zero_entries = [entry for entry in entries if entry["matching_features"] == 0]
            matched_feature_total = sum(
                entry["matching_features"] for entry in entries
            )
            if (
                not show_feature_count
                or not entries
                or matched_feature_total != layer.featureCount()
            ):
                failed = True
            label_priority = None
            if layer.labelsEnabled() and layer.labeling() is not None:
                label_settings = layer.labeling().settings()
                label_priority = int(label_settings.priority)
                if layer.name() in {"IMB", "SITE", "BOITE", "PTECH"}:
                    point_label_priorities[layer.name()] = label_priority
            layers.append({
                "layer": layer.name(),
                "layer_display_name": f"{layer.name()} [{layer.featureCount()}]",
                "feature_count": layer.featureCount(),
                "show_feature_count": show_feature_count,
                "matched_feature_total": matched_feature_total,
                "label_priority": label_priority,
                "legend_entries": entries,
                "retained_zero_count_entries": zero_entries,
            })
        if point_label_priorities.get("IMB", -1) <= point_label_priorities.get("BOITE", -1):
            failed = True
        reports.append({
            "project": str(resolved),
            "point_label_priorities": point_label_priorities,
            "layers": sorted(layers, key=lambda row: row["layer"]),
        })

    print(json.dumps(reports, ensure_ascii=False, indent=2), flush=True)
    # QGIS owns renderer/rule objects through the project.  Releasing the
    # project while Python still holds those wrappers can crash the Windows
    # QGIS runtime during interpreter shutdown, after a valid report was
    # already produced.  Dispose the wrappers before exitQgis().
    project.clear()
    del items, renderer, layer, context, settings, project
    gc.collect()
    app.exitQgis()
    return 2 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

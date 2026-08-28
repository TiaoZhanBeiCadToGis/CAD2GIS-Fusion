# -*- coding: utf-8 -*-
"""Fail when a QGIS business-layer legend advertises zero matching features."""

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
        for layer in project.mapLayers().values():
            if layer.name() not in BUSINESS_LAYERS:
                continue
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
                    "rule_key": item.ruleKey(),
                    "matching_features": counts[item.ruleKey()],
                }
                for item in items
            ]
            zero_entries = [entry for entry in entries if entry["matching_features"] == 0]
            if zero_entries:
                failed = True
            layers.append({
                "layer": layer.name(),
                "feature_count": layer.featureCount(),
                "legend_entries": entries,
                "zero_count_entries": zero_entries,
            })
        reports.append({"project": str(resolved), "layers": sorted(layers, key=lambda row: row["layer"])})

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

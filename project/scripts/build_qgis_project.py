# -*- coding: utf-8 -*-
"""Build a clean, directly viewable eight-layer FTTH QGIS project.

The project intentionally uses QGIS' collision-aware PAL label engine.  Labels
are screen-sized and scale-responsive, but they are not forced through every
other label.  This keeps pan/zoom interactive on dense engineering drawings.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from cad2gis.qgis_style_catalog import load_legend_catalog

from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor, QFont, QImage, QPainter
from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFillSymbol,
    QgsGeometryGeneratorSymbolLayer,
    QgsLayerTreeGroup,
    QgsLineSymbol,
    QgsMapRendererCustomPainterJob,
    QgsMapSettings,
    QgsMarkerSymbol,
    QgsPalLayerSettings,
    QgsProperty,
    QgsProject,
    QgsRasterLayer,
    QgsReferencedRectangle,
    QgsRendererCategory,
    QgsRuleBasedRenderer,
    QgsSimpleLineCallout,
    QgsSymbolLayer,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
)


BOITE_POSE_COLORS = {
    "IMMEUBLE": "#23C9CC",
    "ANCRAGE FACADE": "#2389E8",
    "CHAMBRE": "#F2C230",
    "APPUI": "#F28C28",
    "NICHE": "#A83DE0",
    "ARMOIRE": "#8D6E63",
    "AUTRE": "#78909C",
    "": "#90A4AE",  # Unknown installation
}

LEGEND_CATALOG = load_legend_catalog()


# QGIS layer-tree order is top to bottom.  Infrastructure deliberately sits
# above cable, matching all four supplied Morocco reference projects.
BUSINESS_ORDER = ["PTECH", "SITE", "IMB", "BOITE", "INFRASTRUCTURE", "CABLE", "ZPM", "ZNRO"]

FIELD_ALIASES = {
    "CODE": "CODE",
    "DISPLAY_LABEL": "Map Label",
    "TYPE": "TYPE",
    "TYPE_CABLE": "TYPE_CABLE",
    "SITE_ROLE": "Site Role",
    "FACILITY_ROLE": "Facility Role",
    "INSTALL_ENV": "Installation Environment",
    "BOUNDARY_STATUS": "Boundary Evidence",
    "CAPACITE": "CAPACITE",
    "ORIGINE": "ORIGINE",
    "EXTREMITE": "EXTREMITE",
    "CONNECTED_CABLE": "Connected Cable",
    "SOURCE_CABLE": "Source Cable",
    "ORIGINAL_ID": "Source Identifier",
    "SEMANTIC_STATUS": "Semantic Status",
    "LABEL_SOURCE": "Label Evidence",
    "LABEL_CONFIDENCE": "Label Confidence",
    "CONFIDENCE": "Classification Confidence",
    "HANDLE": "CAD Handle",
    "SOURCE_FILE": "Source CAD",
    "BLOCK_ATTRS": "Raw Block Attributes",
    "TEXT_LABELS": "Nearby CAD Text",
    "CAD_XDATA": "CAD XData",
}

ATTRIBUTE_ORDER = [
    "CODE", "DISPLAY_LABEL", "TYPE", "SITE_ROLE", "TYPE_CABLE", "CAPACITE",
    "FACILITY_ROLE", "INSTALL_ENV", "BOUNDARY_STATUS",
    "ORIGINE", "EXTREMITE", "CONNECTED_CABLE", "SOURCE_CABLE",
    "ORIGINAL_ID", "SEMANTIC_STATUS", "LABEL_SOURCE", "LABEL_CONFIDENCE",
    "CONFIDENCE", "FEATURE_TYPE", "STANDARD_CODE", "HANDLE", "LAYER",
    "SOURCE_CRS", "SOURCE_FILE",
]


def _apply_gpkg_field_definitions(gpkg: Path) -> None:
    """Persist template widths and field comments in the GeoPackage itself.

    GeoPandas deliberately creates unrestricted TEXT columns, which QGIS shows
    as length 0.  That is valid data, but it looks empty next to the supplied
    Shapefile templates.  GDAL can safely add the explicit widths/comments after
    creation without changing any feature values.
    """
    from osgeo import ogr

    schema_path = Path(__file__).resolve().parents[1] / "config" / "morocco_template_schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    dataset = ogr.Open(str(gpkg), 1)
    if dataset is None:
        raise RuntimeError(f"Cannot open GeoPackage for schema update: {gpkg}")
    type_map = {
        "string": ogr.OFTString,
        "integer": ogr.OFTInteger64,
        "real": ogr.OFTReal,
    }
    for layer_name, fields in schema.items():
        layer = dataset.GetLayerByName(layer_name)
        if layer is None:
            continue
        for name, (kind, width, precision) in fields.items():
            index = layer.GetLayerDefn().GetFieldIndex(name)
            comment = FIELD_ALIASES.get(name, name.replace("_", " ").title())
            if index < 0:
                definition = ogr.FieldDefn(name, type_map[kind])
                definition.SetWidth(int(width))
                definition.SetPrecision(int(precision))
                definition.SetComment(comment)
                layer.CreateField(definition)
                continue
            current = layer.GetLayerDefn().GetFieldDefn(index)
            definition = ogr.FieldDefn(current.GetName(), current.GetType())
            definition.SetSubType(current.GetSubType())
            definition.SetWidth(int(width))
            definition.SetPrecision(int(precision))
            definition.SetComment(comment)
            layer.AlterFieldDefn(
                index,
                definition,
                ogr.ALTER_WIDTH_PRECISION_FLAG | ogr.ALTER_COMMENT_FLAG,
            )
    dataset = None


def _configure_attribute_table(layer: QgsVectorLayer) -> None:
    """Expose business values first and keep raw evidence available but quiet."""
    for field_name, alias in FIELD_ALIASES.items():
        index = layer.fields().indexOf(field_name)
        if index >= 0:
            layer.setFieldAlias(index, alias)
    if layer.fields().indexOf("DISPLAY_LABEL") >= 0:
        layer.setDisplayExpression('coalesce("DISPLAY_LABEL", "CODE", "HANDLE")')
    elif layer.fields().indexOf("CODE") >= 0:
        layer.setDisplayExpression('"CODE"')

    config = layer.attributeTableConfig()
    columns = config.columns()
    rank = {name: index for index, name in enumerate(ATTRIBUTE_ORDER)}
    raw_fields = {"CAD_XDATA", "BLOCK_ATTRS", "TEXT_LABELS"}
    for column in columns:
        column.hidden = column.name in raw_fields
        if column.name in {"CODE", "DISPLAY_LABEL", "ORIGINE", "EXTREMITE"}:
            column.width = 190
        elif column.name in {"TYPE", "CAPACITE", "SEMANTIC_STATUS"}:
            column.width = 115
    columns.sort(key=lambda column: (rank.get(column.name, 1000), column.name))
    config.setColumns(columns)
    if layer.fields().indexOf("CODE") >= 0:
        config.setSortExpression('"CODE"')
    layer.setAttributeTableConfig(config)
    layer.setAbstract(
        f"{layer.featureCount()} business record(s). Open Attribute Table to "
        "view values; Layer Properties > Information shows schema only."
    )
    layer.setCustomProperty("cad2gis/record_count", layer.featureCount())


def _label(
    layer: QgsVectorLayer,
    expression: str,
    size: float = 8.5,
    color: str = "#263238",
    curved: bool = False,
    outside: bool = False,
    bold: bool = False,
    italic: bool = False,
    priority: int = 7,
    show_expression: str = "@map_scale <= 5000",
    always_expression: str = "@map_scale <= 180",
    max_labels: int = 250,
) -> None:
    if layer.fields().indexOf(expression) < 0 and not expression.lstrip().upper().startswith("CASE"):
        return
    settings = QgsPalLayerSettings()
    settings.fieldName = expression
    settings.isExpression = expression.lstrip().upper().startswith("CASE")
    # Labels use a paper/screen unit, never map units.  Their visual size thus
    # remains stable while zooming instead of scaling with geographic degrees.
    settings.scaleVisibility = False
    settings.minimumScale = 0.0
    settings.maximumScale = 0.0
    settings.fontLimitPixelSize = False
    settings.fontMinPixelSize = 0
    settings.fontMaxPixelSize = 10000
    # Do not force every label through PAL.  UseAllLabels/displayAll combined
    # with AlwaysShow=TRUE caused QGIS to recompute thousands of colliding
    # candidates after every wheel event.  The reference projects instead let
    # PAL thin conflicting candidates while retaining operational labels at
    # ordinary engineering scales.
    settings.displayAll = False
    settings.limitNumLabels = True
    settings.maxNumLabels = max_labels
    settings.labelPerPart = False
    settings.obstacle = False
    settings.priority = priority
    # Force the per-feature Show property on.  Besides documenting the intent
    # in the QGZ, this prevents an old GUI/session scale filter from being
    # inherited when the project is reopened and resaved.
    settings.dataDefinedProperties().setProperty(
        QgsPalLayerSettings.Property.Show,
        QgsProperty.fromExpression(show_expression),
    )
    settings.dataDefinedProperties().setProperty(
        QgsPalLayerSettings.Property.AlwaysShow,
        QgsProperty.fromExpression(always_expression),
    )
    # A restrained stepped size is cheaper and more legible than scaling text
    # in map units.  Points remain crisp, get slightly larger at close scales,
    # and do not explode when a user reaches 1:1.
    size_expression = (
        "CASE "
        f"WHEN @map_scale <= 150 THEN {size + 2.6:.2f} "
        f"WHEN @map_scale <= 650 THEN {size + 1.6:.2f} "
        f"WHEN @map_scale <= 1600 THEN {size + 0.8:.2f} "
        f"WHEN @map_scale <= 5000 THEN {size:.2f} "
        f"ELSE {max(5.0, size - 0.8):.2f} END"
    )
    settings.dataDefinedProperties().setProperty(
        QgsPalLayerSettings.Property.Size,
        QgsProperty.fromExpression(size_expression),
    )
    if curved:
        # Parallel line labels stay sharp and are more robust than curved PAL
        # candidates when a user zooms to engineering scales such as 1:1.
        settings.placement = Qgis.LabelPlacement.Line
        settings.repeatDistance = 180.0
        settings.repeatDistanceUnit = Qgis.RenderUnit.Millimeters
        settings.mergeLines = True
        line = settings.lineSettings()
        # Short distribution stubs still need their capacity/role label.
        line.setOverrunDistance(80.0)
        line.setOverrunDistanceUnit(Qgis.RenderUnit.Millimeters)
    elif outside:
        # QGIS API name for the GUI's "Cartographic" point placement.
        settings.placement = Qgis.LabelPlacement.OrderedPositionsAroundPoint
        settings.dist = 1.3
    else:
        settings.placement = Qgis.LabelPlacement.OverPoint
    fmt = QgsTextFormat()
    font = QFont("Open Sans")
    font.setBold(bold)
    font.setItalic(italic)
    fmt.setFont(font)
    fmt.setSize(size)
    fmt.setSizeUnit(Qgis.RenderUnit.Points)
    fmt.setColor(QColor(color))
    buffer = QgsTextBufferSettings()
    buffer.setEnabled(True)
    buffer.setSize(0.32)
    buffer.setSizeUnit(Qgis.RenderUnit.Millimeters)
    buffer.setColor(QColor("#FFFFFF"))
    fmt.setBuffer(buffer)
    settings.setFormat(fmt)
    placement = settings.placementSettings()
    placement.setAllowDegradedPlacement(True)
    # Clean collision-aware placement is both faster and clearer.  At close
    # scales AlwaysShow is enabled by expression because the viewport contains
    # only a small subset of the network.
    placement.setOverlapHandling(Qgis.LabelOverlapHandling.PreventOverlap)
    if outside:
        callout = QgsSimpleLineCallout()
        callout.setEnabled(True)
        callout.setMinimumLength(0.8)
        callout.setMinimumLengthUnit(Qgis.RenderUnit.Millimeters)
        callout.setOffsetFromAnchor(0.5)
        callout.setOffsetFromAnchorUnit(Qgis.RenderUnit.Millimeters)
        callout.setLineSymbol(QgsLineSymbol.createSimple({
            "color": "#69737A", "width": "0.18",
        }))
        settings.setCallout(callout)
    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
    layer.setLabelsEnabled(True)
    layer.setScaleBasedVisibility(False)
    layer.setMinimumScale(0.0)
    layer.setMaximumScale(0.0)


def _line_style(layer: QgsVectorLayer) -> None:
    if layer.name() == "CABLE" and layer.fields().indexOf("TYPE_CABLE") >= 0:
        cable_catalog = LEGEND_CATALOG["layers"]["CABLE"]
        categories = []
        capacity_styles = {
            int(value): spec
            for value, spec in cable_catalog["capacity_styles"].items()
        }
        capacity_width_expression = "CASE " + " ".join(
            f'WHEN \"CAPACITE\"={capacity} THEN {spec["width"]}'
            for capacity, spec in capacity_styles.items()
        ) + f' ELSE {cable_catalog["unknown_capacity"]["width"]} END'
        for role in cable_catalog["roles"]:
            value = role["value"]
            if value == "__UNKNOWN__":
                continue
            symbol = QgsLineSymbol.createSimple({
                "color": role["color"], "width": "0.85",
                "line_style": role.get("line_style", "solid"),
            })
            symbol.symbolLayer(0).setDataDefinedProperty(
                QgsSymbolLayer.PropertyStrokeWidth,
                QgsProperty.fromExpression(capacity_width_expression),
            )
            categories.append(QgsRendererCategory(value, symbol, role["label"]))
        unknown_spec = next(
            spec for spec in cable_catalog["roles"]
            if spec["value"] == "__UNKNOWN__"
        )
        unknown = QgsLineSymbol.createSimple({
            "color": unknown_spec["color"], "width": "0.70",
            "line_style": unknown_spec["line_style"],
        })
        unknown.symbolLayer(0).setDataDefinedProperty(
            QgsSymbolLayer.PropertyStrokeWidth,
            QgsProperty.fromExpression(capacity_width_expression),
        )
        categories.append(QgsRendererCategory(None, unknown, unknown_spec["label"]))
        layer.setRenderer(QgsCategorizedSymbolRenderer("TYPE_CABLE", categories))
        layer.setLabelsEnabled(False)
    elif layer.name() == "INFRASTRUCTURE":
        infra_catalog = LEGEND_CATALOG["layers"]["INFRASTRUCTURE"]
        infra_class_expression = (
            "CASE WHEN coalesce(\"TYPE\",'')<>'' THEN \"TYPE\" "
            "WHEN \"FACILITY_ROLE\"='CARRIER' THEN 'CONFIRMED_CARRIER_TYPE_PENDING' "
            "ELSE NULL END"
        )
        categories = []
        for spec in infra_catalog["categories"]:
            value = None if spec["value"] == "__UNKNOWN__" else spec["value"]
            symbol = QgsLineSymbol.createSimple({
                "color": spec["color"], "width": str(spec["width"]),
                "line_style": spec.get("line_style", "solid").replace("_", " "),
            })
            symbol.setOpacity(float(spec.get("opacity", 1.0)))
            categories.append(QgsRendererCategory(value, symbol, spec["label"]))
        layer.setRenderer(QgsCategorizedSymbolRenderer(infra_class_expression, categories))


def _mixed_boite_style(layer: QgsVectorLayer) -> None:
    root = QgsRuleBasedRenderer.Rule(None)
    if layer.geometryType() == Qgis.GeometryType.Polygon:
        fdt_area = QgsFillSymbol.createSimple({
            "color": "#111111", "outline_color": "#7A0018",
            "outline_width": "0.8", "style": "solid",
        })
        root.appendChild(QgsRuleBasedRenderer.Rule(
            fdt_area,
            filterExp="\"TYPE\"='FDT'",
            label="FDT / Rack",
        ))
    point_colors = {
        "FDT": "#C62828", "FAT": "#20C953",
        "PBO": "#20C953", "BPE": "#FFB300",
    }
    point_shapes = {"FDT": "square", "FAT": "circle", "PBO": "circle", "BPE": "diamond"}
    pose_expression = "CASE " + " ".join(
        f'WHEN coalesce("MODE_POSE",\'\')=\'{pose}\' THEN \'{color}\''
        for pose, color in BOITE_POSE_COLORS.items() if pose
    ) + f" ELSE '{BOITE_POSE_COLORS['']}' END"
    status_style_expression = (
        "CASE WHEN \"STATUT\"='EN PROJET' THEN 'dash' "
        "WHEN \"STATUT\"='EN COURS DE DEPLOIEMENT' THEN 'dot' ELSE 'solid' END"
    )
    capacity_size_expression = (
        "CASE WHEN \"CAPACITE\">=144 THEN 6.4 WHEN \"CAPACITE\">=72 THEN 5.9 "
        "WHEN \"CAPACITE\">=24 THEN 5.4 ELSE 4.9 END"
    )
    for subtype, color in point_colors.items():
        if subtype == "FDT":
            # Reconstruct the exact CAD footprint stored by output_writer.
            # Geometry generator output uses map coordinates, so cable/rack
            # contact cannot drift with symbol millimetres or map scale.
            rack_fill = QgsFillSymbol.createSimple({
                "color": "#111111", "outline_color": "#7A0018",
                "outline_width": "0.45",
            })
            marker = QgsGeometryGeneratorSymbolLayer.create({
                "geometryModifier": (
                    "CASE WHEN \"COMMENT\" LIKE 'FDT_WKT=%' "
                    "THEN geom_from_wkt(substr(\"COMMENT\", 9)) "
                    "ELSE buffer($geometry, 1.5) END"
                ),
                "SymbolType": "Fill",
            })
            marker.setSymbolType(Qgis.SymbolType.Fill)
            marker.setSubSymbol(rack_fill)
            symbol = QgsMarkerSymbol([marker])
            label = "FDT / Rack"
        else:
            symbol = QgsMarkerSymbol.createSimple({"name": point_shapes[subtype], "color": color, "outline_color": "#7A0018", "outline_width": "0.45", "size": "5.2"})
            symbol.symbolLayer(0).setDataDefinedProperty(
                QgsSymbolLayer.PropertyFillColor,
                QgsProperty.fromExpression(pose_expression),
            )
            symbol.symbolLayer(0).setDataDefinedProperty(
                QgsSymbolLayer.PropertyStrokeStyle,
                QgsProperty.fromExpression(status_style_expression),
            )
            symbol.setDataDefinedSize(QgsProperty.fromExpression(capacity_size_expression))
            label = subtype
        root.appendChild(QgsRuleBasedRenderer.Rule(symbol, filterExp=f"geometry_type($geometry)='Point' AND \"TYPE\"='{subtype}'", label=label))
    other = QgsMarkerSymbol.createSimple({"name": "diamond", "color": "#546E7A", "outline_color": "#FFFFFF", "size": "5.0"})
    root.appendChild(QgsRuleBasedRenderer.Rule(other, filterExp="geometry_type($geometry)='Point' AND coalesce(\"TYPE\",'') NOT IN ('FDT','FAT','PBO','BPE')", label="Other enclosure"))
    layer.setRenderer(QgsRuleBasedRenderer(root))
    # Morocco templates place BOITE identifiers outside the device symbol in
    # a strong blue italic label.  Cartographic placement gives QGIS eight
    # candidate positions and respects the symbol as an obstacle.
    label_field = "DISPLAY_LABEL" if layer.fields().indexOf("DISPLAY_LABEL") >= 0 else "CODE"
    _label(
        layer, label_field, size=7.9, color="#084BC4",
        outside=True, bold=True, italic=False, priority=10,
        show_expression="@map_scale <= 5000", max_labels=220,
    )


def _default_style(layer: QgsVectorLayer) -> None:
    if layer.name() == "BOITE":
        _mixed_boite_style(layer)
        return
    if layer.geometryType() == Qgis.GeometryType.Line:
        _line_style(layer)
        return
    if layer.geometryType() == Qgis.GeometryType.Point:
        colors = {"PTECH": "#D7193F", "SITE": "#8D5524", "IMB": "#111111"}
        shapes = {"PTECH": "diamond", "SITE": "hexagon", "IMB": "square"}
        point_symbol = QgsMarkerSymbol.createSimple({
            "name": shapes.get(layer.name(), "circle"),
            "color": colors.get(layer.name(), "#1565C0"),
            "outline_color": "#FFFFFF",
            "outline_width": "0.45",
            "size": "4.8",
        })
        if layer.name() == "SITE":
            site_role_color_expression = (
                "CASE WHEN \"SITE_ROLE\"='ROOT' THEN '#8D5524' "
                "WHEN \"SITE_ROLE\"='AGGREGATION' THEN '#F57C00' "
                "WHEN \"SITE_ROLE\"='ACCESS_AGGREGATION' THEN '#FFB74D' "
                "ELSE '#90A4AE' END"
            )
            point_symbol.symbolLayer(0).setDataDefinedProperty(
                QgsSymbolLayer.PropertyFillColor,
                QgsProperty.fromExpression(site_role_color_expression),
            )
        if layer.name() == "PTECH":
            categories = []
            for spec in LEGEND_CATALOG["layers"]["PTECH"]["categories"]:
                values = spec.get("values") or [spec["value"]]
                for value in values:
                    category_value = None if value == "__UNKNOWN__" else value
                    symbol = QgsMarkerSymbol.createSimple({
                        "name": spec.get("shape", "circle"),
                        "color": spec["color"],
                        "outline_color": spec.get("outline_color", "#FFFFFF"),
                        "outline_width": "0.45", "size": "4.8",
                    })
                    categories.append(QgsRendererCategory(category_value, symbol, spec["label"]))
            layer.setRenderer(QgsCategorizedSymbolRenderer("TYPE", categories))
        else:
            layer.renderer().setSymbol(point_symbol)
        if layer.name() == "PTECH":
            label_field = "DISPLAY_LABEL" if layer.fields().indexOf("DISPLAY_LABEL") >= 0 else "CODE"
            _label(
                layer, label_field, size=8.0, color="#30343B",
                outside=True, italic=True, priority=6,
                show_expression=f'coalesce("{label_field}",\'\') <> \'\' AND @map_scale <= 7500',
                max_labels=240,
            )
        elif layer.name() == "SITE":
            label_field = "DISPLAY_LABEL" if layer.fields().indexOf("DISPLAY_LABEL") >= 0 else "CODE"
            _label(
                layer, label_field, size=8.4, color="#8A1018",
                outside=True, bold=True, priority=9,
                show_expression="@map_scale <= 7500", max_labels=80,
            )
        else:
            label_field = "DISPLAY_LABEL" if layer.fields().indexOf("DISPLAY_LABEL") >= 0 else "CODE"
            _label(
                layer, label_field, size=7.4, color="#30343B",
                outside=True, priority=4,
                show_expression="@map_scale <= 1800", max_labels=160,
            )
        return
    if layer.geometryType() == Qgis.GeometryType.Polygon:
        if layer.name() == "ZPM":
            zpm_spec = LEGEND_CATALOG["layers"]["ZPM"]["categories"][0]
            symbol = QgsFillSymbol.createSimple({
                "color": zpm_spec["color"], "style": "solid",
                "outline_color": zpm_spec["color"],
                "outline_width": str(zpm_spec["outline_width"]),
            })
            symbol.setOpacity(float(zpm_spec["fill_opacity"]))
            boundary_style_expression = (
                "CASE WHEN \"BOUNDARY_STATUS\" IN ('GIS_VERIFIED','AUTHORITATIVE') THEN 'solid' "
                "WHEN \"BOUNDARY_STATUS\"='SOURCE_CONFIRMED' THEN 'dash' "
                "WHEN \"BOUNDARY_STATUS\"='ALGORITHM_CANDIDATE' THEN 'dash dot' ELSE 'dot' END"
            )
            symbol.symbolLayer(0).setDataDefinedProperty(
                QgsSymbolLayer.PropertyStrokeStyle,
                QgsProperty.fromExpression(boundary_style_expression),
            )
        elif layer.name() == "ZNRO":
            root = QgsRuleBasedRenderer.Rule(None)
            for spec in LEGEND_CATALOG["layers"]["ZNRO"]["categories"]:
                values = spec.get("values") or [spec["value"]]
                if spec["value"] == "__UNKNOWN__":
                    expression = (
                        'coalesce("BOUNDARY_STATUS",\'\') NOT IN '
                        "('AUTHORITATIVE','SOURCE_CONFIRMED','GIS_VERIFIED','ALGORITHM_CANDIDATE')"
                    )
                else:
                    quoted = ",".join(f"'{value}'" for value in values)
                    expression = f'"BOUNDARY_STATUS" IN ({quoted})'
                child_symbol = QgsFillSymbol.createSimple({
                    "color": spec["color"], "style": "solid",
                    "outline_color": spec["color"],
                    "outline_width": str(spec["outline_width"]),
                    "outline_style": spec.get("line_style", "solid").replace("_", " "),
                })
                child_symbol.setOpacity(float(spec["fill_opacity"]))
                root.appendChild(QgsRuleBasedRenderer.Rule(
                    child_symbol, filterExp=expression, label=spec["label"],
                ))
            layer.setRenderer(QgsRuleBasedRenderer(root))
            return
        else:
            symbol = QgsFillSymbol.createSimple({
                "color": "#D45A2A", "style": "solid",
                "outline_color": "#D32F2F", "outline_width": "0.8",
            })
            symbol.setOpacity(0.045)
        layer.renderer().setSymbol(symbol)


def _add_layer(
    project: QgsProject,
    gpkg: Path,
    name: str,
    group: QgsLayerTreeGroup,
    visible: bool = True,
    shape_dir: Path | None = None,
) -> QgsVectorLayer | None:
    shape_path = shape_dir / f"{name}.shp" if shape_dir else None
    source = str(shape_path) if shape_path and shape_path.exists() else f"{gpkg}|layername={name}"
    layer = QgsVectorLayer(source, name, "ogr")
    if not layer.isValid():
        return None
    project.addMapLayer(layer, False)
    node = group.addLayer(layer)
    node.setItemVisibilityChecked(visible)
    return layer


def _add_xyz(
    project: QgsProject,
    name: str,
    url: str,
    visible: bool,
    attribution: str = "",
    attribution_url: str = "",
) -> QgsRasterLayer | None:
    uri = f"type=xyz&url={url}&zmin=0&zmax=20"
    layer = QgsRasterLayer(uri, name, "wms")
    if not layer.isValid():
        return None
    if attribution:
        layer.setAttribution(attribution)
    if attribution_url:
        layer.setAttributionUrl(attribution_url)
    project.addMapLayer(layer, False)
    node = project.layerTreeRoot().addLayer(layer)
    node.setItemVisibilityChecked(visible)
    return layer


def _add_local_raster(
    project: QgsProject,
    name: str,
    path: Path,
    visible: bool,
    attribution: str = "",
    attribution_url: str = "",
) -> QgsRasterLayer | None:
    if not path.exists():
        return None
    layer = QgsRasterLayer(str(path), name)
    if not layer.isValid():
        return None
    if attribution:
        layer.setAttribution(attribution)
    if attribution_url:
        layer.setAttributionUrl(attribution_url)
    project.addMapLayer(layer, False)
    node = project.layerTreeRoot().addLayer(layer)
    node.setItemVisibilityChecked(visible)
    return layer


def _profile_for(gpkg: Path, requested: str) -> str:
    if requested != "auto":
        return requested
    token = gpkg.stem.upper()
    if any(part in token for part in ("GORONTALO", "HUTABOHU", "DUSUN MENARA")):
        return "indonesia"
    return "morocco"


def build(
    gpkg: Path,
    output: Path,
    preview: Path | None,
    profile: str = "auto",
    basemap_mode: str = "auto",
    shape_dir: Path | None = None,
) -> dict:
    _apply_gpkg_field_definitions(gpkg)
    project = QgsProject.instance()
    project.clear()
    # A template delivery must remain portable when the entire project folder
    # is copied.  The QGZ therefore stores relative references to Shape/*.shp.
    try:
        project.setFilePathStorage(Qgis.FilePathType.Relative)
    except (AttributeError, TypeError):
        pass
    profile = _profile_for(gpkg, profile)
    project.setTitle(f"{gpkg.stem} - FTTH Routing Plan")
    engine = project.labelingEngineSettings()
    engine.setFlag(Qgis.LabelingFlag.UseAllLabels, False)
    engine.setFlag(Qgis.LabelingFlag.UsePartialCandidates, True)
    project.setLabelingEngineSettings(engine)
    root = project.layerTreeRoot()

    visible_layers = []
    for name in BUSINESS_ORDER:
        layer = _add_layer(
            project, gpkg, name, root, visible=True, shape_dir=shape_dir
        )
        if layer:
            _default_style(layer)
            _configure_attribute_table(layer)
            visible_layers.append(layer)
    data_crs = next(
        (layer.crs() for layer in visible_layers
         if layer.featureCount() > 0 and layer.crs().isValid()),
        None,
    )
    # Morocco has explicit CRS evidence and is rendered in a metric CRS.  The
    # Indonesia drawing has no explicit georeferencing: keep its local CAD
    # coordinates undeclared and never place it over a web map by guesswork.
    project_crs = data_crs
    if data_crs is not None:
        metric_authid = "EPSG:26192" if profile == "morocco" else "EPSG:3857"
        metric_crs = QgsCoordinateReferenceSystem(metric_authid)
        if metric_crs.isValid():
            project_crs = metric_crs
    if project_crs is not None and project_crs.isValid():
        project.setCrs(project_crs)
    else:
        project.setCrs(QgsCoordinateReferenceSystem())

    has_declared_crs = data_crs is not None and data_crs.isValid()
    add_basemaps = basemap_mode == "on" or (
        basemap_mode == "auto" and has_declared_crs
    )
    # Even an explicit --basemap on cannot make an unreferenced CAD drawing
    # geographic; omit it and report that decision instead of fabricating CRS.
    add_basemaps = add_basemaps and has_declared_crs
    basemaps = []
    osm = None
    if add_basemaps:
        # Match the supplied Morocco projects: two global XYZ layers sit
        # beside the eight business layers. Label size/visibility is handled
        # by PAL in screen units and is independent of whether tiles are local
        # or remote. OSM is the default; hybrid imagery is opt-in and sits
        # above OSM so enabling it has an immediate visual effect.
        satellite = _add_xyz(
            project, "Google Satellite Hybrid",
            "https://mt1.google.com/vt/lyrs%3Dy%26x%3D{x}%26y%3D{y}%26z%3D{z}",
            visible=False,
            attribution="Google",
            attribution_url="https://www.google.com/help/terms_maps/",
        )
        if satellite:
            basemaps.append(satellite)
        osm = _add_xyz(
            project, "OpenStreetMap",
            "https://tile.openstreetmap.org/{z}/{x}/{y}.png", visible=True,
            attribution="© OpenStreetMap contributors",
            attribution_url="https://www.openstreetmap.org/copyright",
        )
        if osm:
            basemaps.append(osm)
    # 独立 PyQGIS 生成工程时没有 GUI 画布；若不显式保存默认范围，QGIS
    # 首次打开会停在世界/空白范围，看起来像“没有数据”。
    extent = None
    default_extent = None
    # Point assets define the operational core more reliably than long cable
    # or infrastructure strokes, which may contain a remote inset/detail.  Use
    # lines only as a fallback when no device/pole features exist.
    extent_layers = [
        layer for layer in visible_layers
        if layer.name() in {"BOITE", "PTECH", "SITE", "IMB"} and layer.featureCount() > 0
    ]
    if not extent_layers:
        extent_layers = [
            layer for layer in visible_layers
            if layer.name() in {"CABLE", "INFRASTRUCTURE"} and layer.featureCount() > 0
        ]
    for layer in extent_layers:
        if layer.featureCount() <= 0:
            continue
        if extent is None:
            extent = layer.extent()
        else:
            extent.combineExtentWith(layer.extent())
    if extent is not None and not extent.isEmpty():
        if data_crs is not None and data_crs.isValid() and project.crs().isValid() and data_crs != project.crs():
            extent = QgsCoordinateTransform(data_crs, project.crs(), project).transformBoundingBox(extent)
        extent.scale(1.05)
        default_extent = extent
        project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(extent, project.crs()))

    style_files = []
    metadata_files = []
    if shape_dir is not None:
        shape_dir.mkdir(parents=True, exist_ok=True)
        for layer in visible_layers:
            qml = shape_dir / f"{layer.name()}.qml"
            qmd = shape_dir / f"{layer.name()}.qmd"
            layer.saveNamedStyle(str(qml))
            layer.saveNamedMetadata(str(qmd))
            if qml.exists():
                style_files.append(qml.name)
            if qmd.exists():
                metadata_files.append(qmd.name)

    project.write(str(output))
    check = QgsProject()
    ok = check.read(str(output))
    invalid = [layer.name() for layer in check.mapLayers().values() if not layer.isValid()]

    if preview and visible_layers:
        extent = default_extent
        if extent is None:
            for layer in visible_layers:
                if layer.featureCount() <= 0:
                    continue
                if extent is None:
                    extent = layer.extent()
                else:
                    extent.combineExtentWith(layer.extent())
        if extent is not None and not extent.isEmpty():
            if default_extent is None and data_crs is not None and data_crs.isValid() and project.crs().isValid() and data_crs != project.crs():
                extent = QgsCoordinateTransform(data_crs, project.crs(), project).transformBoundingBox(extent)
            if default_extent is None:
                extent.scale(1.05)
            settings = QgsMapSettings()
            # A deterministic local preview must never wait on XYZ network
            # requests.  The saved QGZ still contains both basemaps; only the
            # build-time PNG omits them.
            settings.setLayers(visible_layers)
            settings.setDestinationCrs(project.crs())
            settings.setBackgroundColor(QColor("#FAFAFA"))
            settings.setExtent(extent)
            settings.setOutputSize(QSize(1800, 1100))
            settings.setFlag(Qgis.MapSettingsFlag.DrawLabeling, True)
            image = QImage(settings.outputSize(), QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(QColor("#FAFAFA"))
            painter = QPainter(image)
            job = QgsMapRendererCustomPainterJob(settings, painter)
            job.start()
            job.waitForFinished()
            painter.end()
            image.save(str(preview))
    return {
        "read_ok": ok,
        "layer_count": len(check.mapLayers()),
        "root_children": [node.name() for node in check.layerTreeRoot().children()],
        "invalid_layers": invalid,
        "profile": profile,
        "data_crs": data_crs.authid() if data_crs is not None and data_crs.isValid() else None,
        "project_crs": project.crs().authid() if project.crs().isValid() else None,
        "basemaps_added": [layer.name() for layer in basemaps],
        "shape_dir": str(shape_dir) if shape_dir else None,
        "qml_count": len(style_files),
        "qmd_count": len(metadata_files),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("gpkg", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--preview", type=Path)
    parser.add_argument("--profile", choices=("auto", "morocco", "indonesia"), default="auto")
    parser.add_argument("--basemap", choices=("auto", "on", "off"), default="auto")
    parser.add_argument(
        "--shape-dir", type=Path,
        help="Template Shape directory. QGZ will load these Shapefiles and write eight QML/QMD files there.",
    )
    args = parser.parse_args()
    app = QgsApplication([], False)
    app.initQgis()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.preview:
        args.preview.parent.mkdir(parents=True, exist_ok=True)
    result = build(
        args.gpkg.resolve(),
        args.output.resolve(),
        args.preview.resolve() if args.preview else None,
        profile=args.profile,
        basemap_mode=args.basemap,
        shape_dir=args.shape_dir.resolve() if args.shape_dir else None,
    )
    print(result)
    app.exitQgis()
    return 0 if result["read_ok"] and not result["invalid_layers"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

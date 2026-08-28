# -*- coding: utf-8 -*-
"""Build a clean, directly viewable eight-layer FTTH QGIS project.

The project intentionally uses QGIS' collision-aware PAL label engine.  Labels
are screen-sized and scale-responsive, but they are not forced through every
other label.  This keeps pan/zoom interactive on dense engineering drawings.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cad2gis.drawing_semantics import CABLE_LEGEND_LABELS

from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor, QFont, QImage, QPainter
from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFillSymbol,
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
    QgsSingleSymbolRenderer,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
)


# QGIS layer-tree order is top to bottom.  Infrastructure deliberately sits
# above cable, matching all four supplied Morocco reference projects.
BUSINESS_ORDER = ["PTECH", "SITE", "IMB", "BOITE", "INFRASTRUCTURE", "CABLE", "ZPM", "ZNRO"]

FIELD_ALIASES = {
    "CODE": "Asset ID",
    "DISPLAY_LABEL": "Map Label",
    "TYPE": "Asset Type",
    "TYPE_CABLE": "Cable Role",
    "CAPACITE": "Capacity (FO)",
    "ORIGINE": "From Asset",
    "EXTREMITE": "To Asset",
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
    "CODE", "DISPLAY_LABEL", "TYPE", "TYPE_CABLE", "CAPACITE",
    "ORIGINE", "EXTREMITE", "CONNECTED_CABLE", "SOURCE_CABLE",
    "ORIGINAL_ID", "SEMANTIC_STATUS", "LABEL_SOURCE", "LABEL_CONFIDENCE",
    "CONFIDENCE", "FEATURE_TYPE", "STANDARD_CODE", "HANDLE", "LAYER",
    "SOURCE_CRS", "SOURCE_FILE",
]

# One policy hook controls interactive PAL behaviour for every semantic layer.
# Keeping it centralized prevents one layer from silently re-enabling forced
# overlaps or an expensive "show everything" placement pass.
INTERACTIVE_LABEL_POLICY = {
    "prevent_overlap": True,
    "allow_degraded_candidates": True,
    "point_distance_mm": 1.6,
    "use_partial_candidates": True,
    # Screen-unit steps keep overview labels compact and enlarge them only
    # when the user reaches engineering detail; no layer or source is changed.
    "size_steps": ((150, 2.6), (650, 1.6), (1600, 0.8), (5000, 0.0)),
}


def _install_interactive_canvas_hook(project: QgsProject) -> str:
    """Embed the portable label-first canvas hook in the QGZ.

    QGIS commits PAL results only when its unified render job finishes.  A slow
    remote XYZ request can therefore delay labels even though vector features
    are already visible in a partial canvas update.  The hook performs a
    transparent label-only pass for the existing business layers and removes
    it after the normal render; it never changes the layer tree or data source.
    """

    hook_path = Path(__file__).with_name("qgis_interactive_label_hook.py")
    hook_code = hook_path.read_text(encoding="utf-8")
    project.writeEntry("Macros", "/pythonCode", hook_code)
    project.writeEntry(
        "cad2gis", "/interactive_canvas_hook", "remote_xyz_label_first_v1"
    )
    return hook_path.name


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
    show_expression: str = "TRUE",
    max_labels: int = 0,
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
    # All identifiers remain in the attribute table, while PAL dynamically
    # exposes the collision-free subset for the current scale. Forcing every
    # label made dense maps overlap and magnified the wait for remote XYZ jobs.
    settings.displayAll = False
    settings.limitNumLabels = max_labels > 0
    settings.maxNumLabels = max_labels if max_labels > 0 else 0
    settings.labelPerPart = False
    settings.obstacle = outside
    settings.priority = priority
    settings.zIndex = priority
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
        settings.dist = INTERACTIVE_LABEL_POLICY["point_distance_mm"]
        settings.distUnits = Qgis.RenderUnit.Millimeters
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
    placement.setAllowDegradedPlacement(
        INTERACTIVE_LABEL_POLICY["allow_degraded_candidates"]
    )
    placement.setOverlapHandling(
        Qgis.LabelOverlapHandling.PreventOverlap
        if INTERACTIVE_LABEL_POLICY["prevent_overlap"]
        else Qgis.LabelOverlapHandling.AllowOverlapIfRequired
    )
    properties = settings.dataDefinedProperties()
    properties.setProperty(
        QgsPalLayerSettings.Show, QgsProperty.fromExpression(show_expression),
    )
    size_cases = " ".join(
        f"WHEN @map_scale <= {scale} THEN {size + delta:.2f}"
        for scale, delta in INTERACTIVE_LABEL_POLICY["size_steps"]
    )
    properties.setProperty(
        QgsPalLayerSettings.Size,
        QgsProperty.fromExpression(
            f"CASE {size_cases} ELSE {max(5.0, size - 0.8):.2f} END"
        ),
    )
    settings.setDataDefinedProperties(properties)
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
    if layer.name() == "CABLE" and layer.fields().indexOf("CAPACITE") >= 0:
        records = list(layer.getFeatures())
        cable_type_index = layer.fields().indexOf("TYPE_CABLE")
        capacity_index = layer.fields().indexOf("CAPACITE")

        def feature_cable_type(feature) -> str:
            if cable_type_index < 0:
                return ""
            return str(feature[cable_type_index] or "").strip().upper()

        def capacity(feature):
            try:
                value = float(feature[capacity_index])
                return None if math.isnan(value) else int(round(value))
            except (TypeError, ValueError):
                return None

        colors = {144: "#1746D1", 72: "#E53935", 64: "#6A1B9A", 48: "#20B848", 24: "#D94FD5", 12: "#F57C00"}
        root = QgsRuleBasedRenderer.Rule(None)
        non_optical = "'SLING_WIRE','DROP_DUCT','FEEDER_CABLE_ROUTE'"
        special = {
            "SLING_WIRE": ("#00C7D9", "solid", CABLE_LEGEND_LABELS["SLING_WIRE"]),
            "DROP_DUCT": ("#1746D1", "dash", CABLE_LEGEND_LABELS["DROP_DUCT"]),
            "FEEDER_CABLE_ROUTE": (
                "#111111", "solid", CABLE_LEGEND_LABELS["FEEDER_CABLE_ROUTE"],
            ),
        }
        for cable_class, (color, style, label) in special.items():
            if not any(feature_cable_type(record) == cable_class for record in records):
                continue
            symbol = QgsLineSymbol.createSimple({
                "color": color, "width": "0.90", "line_style": style,
            })
            root.appendChild(QgsRuleBasedRenderer.Rule(
                symbol, filterExp=f'"TYPE_CABLE"=\'{cable_class}\'', label=label,
            ))
        for value, color in colors.items():
            if not any(
                feature_cable_type(record) not in special and capacity(record) == value
                for record in records
            ):
                continue
            symbol = QgsLineSymbol.createSimple({"color": color, "width": "0.85"})
            root.appendChild(QgsRuleBasedRenderer.Rule(
                symbol,
                filterExp=(
                    f'coalesce("TYPE_CABLE",\'\') NOT IN ({non_optical}) '
                    f'AND "CAPACITE"={value}'
                ),
                label=f"{value} FO",
            ))
        if any(
            feature_cable_type(record) not in special and capacity(record) is None
            for record in records
        ):
            root.appendChild(QgsRuleBasedRenderer.Rule(
                QgsLineSymbol.createSimple({"color": "#607D8B", "width": "0.70"}),
                filterExp=(
                    f'coalesce("TYPE_CABLE",\'\') NOT IN ({non_optical}) '
                    'AND "CAPACITE" IS NULL'
                ),
                label="Optical capacity unknown",
            ))
        layer.setRenderer(QgsRuleBasedRenderer(root))
        # Fibre count is already encoded by the categorized legend. Repeating
        # it on every route adds clutter and increases PAL placement work.
        layer.setLabelsEnabled(False)
    elif layer.name() == "INFRASTRUCTURE":
        type_index = layer.fields().indexOf("TYPE")
        present = {
            str(feature[type_index] or "").strip().upper()
            for feature in layer.getFeatures()
        } if type_index >= 0 else set()
        definitions = [
            ("UNDERGROUND", {"color": "#6A1B9A", "width": "0.95"}, "Underground"),
            ("AERIAL", {"color": "#0288D1", "width": "0.95", "line_style": "dash"}, "Aerial"),
            ("FACADE", {"color": "#EF6C00", "width": "0.95", "line_style": "dash"}, "Facade"),
            ("BUILDING", {"color": "#20B848", "width": "0.95", "line_style": "dash"}, "Building"),
        ]
        categories = [
            QgsRendererCategory(value, QgsLineSymbol.createSimple(symbol), label)
            for value, symbol, label in definitions
            if value in present
        ]
        if present - {item[0] for item in definitions}:
            categories.append(QgsRendererCategory(
                None,
                QgsLineSymbol.createSimple({"color": "#78909C", "width": "0.85"}),
                "Other",
            ))
        layer.setRenderer(QgsCategorizedSymbolRenderer(
            "TYPE", categories,
        ))


def _mixed_boite_style(layer: QgsVectorLayer) -> None:
    root = QgsRuleBasedRenderer.Rule(None)
    records = list(layer.getFeatures())
    type_index = layer.fields().indexOf("TYPE")

    def feature_subtype(feature) -> str:
        return str(feature[type_index] or "").strip().upper() if type_index >= 0 else ""

    present_types = {feature_subtype(feature) for feature in records}
    point_colors = {
        "FAT": "#20C953", "PBO": "#20C953", "BPE": "#FFB300",
    }
    point_shapes = {"FAT": "circle", "PBO": "circle", "BPE": "diamond"}
    for boite_type, color in point_colors.items():
        if boite_type not in present_types:
            continue
        symbol = QgsMarkerSymbol.createSimple({"name": point_shapes[boite_type], "color": color, "outline_color": "#7A0018", "outline_width": "0.45", "size": "5.2"})
        label = boite_type
        root.appendChild(QgsRuleBasedRenderer.Rule(symbol, filterExp=f"geometry_type($geometry)='Point' AND \"TYPE\"='{boite_type}'", label=label))
    if present_types - set(point_colors):
        other = QgsMarkerSymbol.createSimple({"name": "diamond", "color": "#546E7A", "outline_color": "#FFFFFF", "size": "5.0"})
        root.appendChild(QgsRuleBasedRenderer.Rule(other, filterExp="geometry_type($geometry)='Point' AND coalesce(\"TYPE\",'') NOT IN ('FAT','PBO','BPE')", label="Other enclosure"))
    layer.setRenderer(QgsRuleBasedRenderer(root))
    # Morocco templates place BOITE identifiers outside the device symbol in
    # a strong blue italic label.  Cartographic placement gives QGIS eight
    # candidate positions and respects the symbol as an obstacle.
    label_field = "DISPLAY_LABEL" if layer.fields().indexOf("DISPLAY_LABEL") >= 0 else "CODE"
    _label(
        layer, label_field, size=7.9, color="#084BC4",
        outside=True, bold=True, italic=False, priority=10,
        # No scale gate: confirmed business identifiers must remain available
        # from the project overview down to engineering-detail zoom levels.
        show_expression=f'coalesce("{label_field}",\'\') <> \'\'', max_labels=0,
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
        layer.setRenderer(QgsSingleSymbolRenderer(QgsMarkerSymbol.createSimple({
            "name": shapes.get(layer.name(), "circle"),
            "color": colors.get(layer.name(), "#1565C0"),
            "outline_color": "#FFFFFF",
            "outline_width": "0.45",
            "size": "4.8",
        })))
        if layer.name() == "SITE" and layer.fields().indexOf("TYPE") >= 0:
            present_types = {
                str(feature["TYPE"] or "").strip().upper()
                for feature in layer.getFeatures()
            }
            if "FDT" in present_types:
                categories = [QgsRendererCategory(
                    "FDT",
                    QgsMarkerSymbol.createSimple({
                        "name": "square", "color": "#8D5524",
                        "outline_color": "#FFFFFF", "outline_width": "0.45",
                        "size": "4.8",
                    }),
                    "FDT / Site",
                )]
                if present_types - {"FDT"}:
                    categories.append(QgsRendererCategory(
                        None,
                        QgsMarkerSymbol.createSimple({
                            "name": "hexagon", "color": "#8D5524",
                            "outline_color": "#FFFFFF", "outline_width": "0.45",
                            "size": "4.8",
                        }),
                        "Other site",
                    ))
                layer.setRenderer(QgsCategorizedSymbolRenderer("TYPE", categories))
        if layer.name() == "PTECH":
            label_field = "DISPLAY_LABEL" if layer.fields().indexOf("DISPLAY_LABEL") >= 0 else "CODE"
            _label(
                layer, label_field, size=8.0, color="#30343B",
                outside=True, italic=True, priority=6,
                show_expression=f'coalesce("{label_field}",\'\') <> \'\'',
                max_labels=0,
            )
        elif layer.name() == "SITE":
            label_field = "DISPLAY_LABEL" if layer.fields().indexOf("DISPLAY_LABEL") >= 0 else "CODE"
            _label(
                layer, label_field, size=8.4, color="#8A1018",
                outside=True, bold=True, priority=9,
                show_expression=f'coalesce("{label_field}",\'\') <> \'\'', max_labels=0,
            )
        else:
            label_field = "DISPLAY_LABEL" if layer.fields().indexOf("DISPLAY_LABEL") >= 0 else "CODE"
            _label(
                layer, label_field, size=7.4, color="#30343B",
                outside=True, priority=4,
                show_expression=f'coalesce("{label_field}",\'\') <> \'\'', max_labels=0,
            )
        return
    if layer.geometryType() == Qgis.GeometryType.Polygon:
        if layer.name() == "ZPM":
            symbol = QgsFillSymbol.createSimple({
                "color": "#2F8EDB", "style": "solid",
                "outline_color": "#2F8EDB", "outline_width": "0.7",
            })
            symbol.setOpacity(0.055)
        else:
            symbol = QgsFillSymbol.createSimple({
                "color": "#D45A2A", "style": "solid",
                "outline_color": "#D32F2F", "outline_width": "0.8",
            })
            symbol.setOpacity(0.045)
        layer.setRenderer(QgsSingleSymbolRenderer(symbol))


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
    max_zoom: int = 20,
) -> QgsRasterLayer | None:
    uri = f"type=xyz&url={url}&zmin=0&zmax={max_zoom}"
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
    # Direct QGIS builds have no reliable drawing-profile evidence.  Never
    # infer business semantics from a filename; the complete-delivery wrapper
    # passes the profile detected by the CAD pipeline.
    return "generic"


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
    engine.setFlag(
        Qgis.LabelingFlag.UsePartialCandidates,
        INTERACTIVE_LABEL_POLICY["use_partial_candidates"],
    )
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
            # The public standard tile service is defined for zooms 0..19.
            # Requesting z20 at engineering scales kept the unified QGIS render
            # job open while invalid/missing tiles retried, delaying final labels.
            max_zoom=19,
        )
        if osm:
            basemaps.append(osm)
    interactive_hook = _install_interactive_canvas_hook(project) if osm else None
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
        "interactive_canvas_hook": interactive_hook,
        "shape_dir": str(shape_dir) if shape_dir else None,
        "qml_count": len(style_files),
        "qmd_count": len(metadata_files),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("gpkg", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--preview", type=Path)
    parser.add_argument(
        "--profile", choices=("auto", "generic", "morocco", "indonesia"),
        default="auto",
    )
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

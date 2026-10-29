# -*- coding: utf-8 -*-
"""Build a clean, directly viewable eight-layer FTTH QGIS project.

The project intentionally uses QGIS' collision-aware PAL label engine.  Labels
are screen-sized and scale-responsive, but they are not forced through every
other label.  This keeps pan/zoom interactive on dense engineering drawings.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from urllib.parse import quote

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cad2gis.qgis_style_catalog import (
    imb_review_filter_expression,
    load_legend_catalog,
    observed_legend_entries,
    point_label_expression,
    point_label_minimum_scale,
    point_label_show_expression,
    resolve_qgis_filter_expression,
)
from cad2gis.qgis_value_domains import (
    ValueDomainResult,
    load_profile_value_maps,
    qgis_value_map_config,
    resolve_physical_field_name,
    write_value_domain_snapshot,
)

# Python 3.8+ no longer searches PATH for dependent DLLs of extension
# modules.  Some OSGeo/QGIS batch launchers therefore locate Python itself
# but still fail while importing PyQt5.QtCore.  Register the installation
# DLL directories before importing qgis/PyQt and keep the handles alive.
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
from qgis.PyQt.QtGui import QColor, QFont, QImage, QPainter
from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsEditorWidgetSetup,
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
    QgsRuleBasedRenderer,
    QgsSimpleLineCallout,
    QgsSymbolLayer,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
)


LEGEND_CATALOG = load_legend_catalog()
FIELD_NAME_ALIASES = json.loads(
    (PROJECT_ROOT / "config" / "field_truncation_aliases.json").read_text(
        encoding="utf-8"
    )
)
FIELD_NAME_ALIASES.pop("_meta", None)


# QGIS layer-tree order is top to bottom.  Infrastructure deliberately sits
# above cable, matching all four supplied Morocco reference projects.
BUSINESS_ORDER = ["PTECH", "SITE", "IMB", "BOITE", "INFRASTRUCTURE", "CABLE", "ZPM", "ZNRO"]

FIELD_COMMENTS = {
    "CODE": "Asset ID",
    "DISPLAY_LABEL": "Map Label",
    "TYPE": "Asset Type",
    "TYPE_CABLE": "Cable Role",
    "MODE_POSE": "Installation / Mounting",
    "TYPE_BATIMENT": "Building Type",
    "SITE_ROLE": "Site Role",
    "FUNCTION_ROLE": "Enclosure Function",
    "FACILITY_ROLE": "Facility Role",
    "BOUNDARY_STATUS": "Boundary Evidence",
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
    "CODE", "DISPLAY_LABEL", "TYPE", "TYPE_CABLE", "MODE_POSE",
    "TYPE_BATIMENT", "SITE_ROLE", "FUNCTION_ROLE", "FACILITY_ROLE",
    "BOUNDARY_STATUS", "CAPACITE",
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
            comment = FIELD_COMMENTS.get(name, name.replace("_", " ").title())
            if index < 0:
                definition = ogr.FieldDefn(name, type_map[kind])
                definition.SetWidth(int(width))
                definition.SetPrecision(int(precision))
                definition.SetComment(comment)
                layer.CreateField(definition)
                continue
            current = layer.GetLayerDefn().GetFieldDefn(index)
            if (current.GetWidth() == int(width) and current.GetPrecision() == int(precision)
                    and current.GetComment() == comment):
                continue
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


def _clear_display_aliases(layer: QgsVectorLayer) -> None:
    """Keep canonical delivery field names visible in QML and QGZ.

    Loading a Shapefile can automatically apply its existing sidecar QML.
    Without an explicit reset, legacy aliases such as ``From Asset`` are then
    serialized back into every rebuilt style and project.
    """
    for index in range(len(layer.fields())):
        if str(layer.attributeAlias(index) or "").strip():
            layer.setFieldAlias(index, "")


def _configure_editor_value_maps(
    layer: QgsVectorLayer,
    domains: ValueDomainResult,
) -> tuple[list[str], list[str]]:
    """Apply profile-authorized value maps to canonical or SHP-truncated fields."""

    available_fields = [field.name() for field in layer.fields()]
    applied: list[str] = []
    missing: list[str] = []
    for (layer_name, canonical_field), options in domains.value_maps.items():
        if layer_name != layer.name():
            continue
        physical_field = resolve_physical_field_name(
            available_fields, canonical_field, FIELD_NAME_ALIASES
        )
        qualified_name = f"{layer_name}.{canonical_field}"
        if physical_field is None:
            missing.append(qualified_name)
            continue
        index = layer.fields().indexOf(physical_field)
        layer.setEditorWidgetSetup(
            index,
            QgsEditorWidgetSetup("ValueMap", qgis_value_map_config(options)),
        )
        applied.append(qualified_name)
    return applied, missing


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
    minimum_scale: float = 0.0,
) -> None:
    if layer.fields().indexOf(expression) < 0 and not expression.lstrip().upper().startswith("CASE"):
        return
    settings = QgsPalLayerSettings()
    settings.fieldName = expression
    settings.isExpression = expression.lstrip().upper().startswith("CASE")
    # Labels use a paper/screen unit, never map units.  Their visual size thus
    # remains stable while zooming instead of scaling with geographic degrees.
    settings.scaleVisibility = minimum_scale > 0
    settings.minimumScale = minimum_scale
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


def _plain_records(layer: QgsVectorLayer) -> list[dict[str, object]]:
    names = [field.name() for field in layer.fields()]
    records = []
    for feature in layer.getFeatures():
        row = {}
        comment_fields = set()
        for name in names:
            value = feature[name]
            try:
                if value is None or value.isNull():
                    value = None
            except AttributeError:
                pass
            row[name] = value
            canonical = FIELD_NAME_ALIASES.get(name)
            if canonical and canonical not in row:
                row[canonical] = value
        # Shapefile cannot carry the rich extension schema.  output_writer
        # therefore preserves selected provenance as KEY=VALUE pairs in
        # COMMENT.  Rehydrate those presentation keys for generic legend
        # selection; the underlying business table remains untouched.
        for token in str(row.get("COMMENT") or "").split(";"):
            if "=" not in token:
                continue
            key, value = (part.strip() for part in token.split("=", 1))
            if key and value and not row.get(key):
                row[key] = value
                comment_fields.add(key)
        row["__COMMENT_FIELDS__"] = comment_fields
        records.append(row)
    return records


def _catalog_symbol(
    layer: QgsVectorLayer,
    spec: dict[str, object],
    imb_review_expression: str = "",
):
    color = str(spec.get("color") or "#78909C")
    line_style = str(spec.get("line_style") or "solid").replace("_", " ")
    if layer.geometryType() == Qgis.GeometryType.Line:
        symbol = QgsLineSymbol.createSimple({
            "color": color,
            "width": str(spec.get("width") or 0.90),
            "line_style": line_style,
        })
        symbol.setOpacity(float(spec.get("opacity") or 1.0))
        return symbol
    if layer.geometryType() == Qgis.GeometryType.Polygon:
        symbol = QgsFillSymbol.createSimple({
            "color": color,
            "style": "solid",
            "outline_color": str(spec.get("outline_color") or color),
            "outline_width": str(spec.get("outline_width") or 1.10),
            "outline_style": line_style,
        })
        symbol.setOpacity(float(spec.get("fill_opacity") or spec.get("opacity") or 0.10))
        return symbol
    symbol = QgsMarkerSymbol.createSimple({
        "name": str(spec.get("shape") or "circle"),
        "color": color,
        "outline_color": str(spec.get("outline_color") or "#FFFFFF"),
        "outline_width": str(spec.get("outline_width") or 0.45),
        "size": str(spec.get("size") or (5.2 if layer.name() == "BOITE" else 4.8)),
    })
    return symbol


def _catalog_renderer(layer: QgsVectorLayer) -> list[dict[str, object]]:
    records = _plain_records(layer)
    entries = observed_legend_entries(
        layer.name(),
        records,
        LEGEND_CATALOG,
        include_empty=bool(
            LEGEND_CATALOG["display"]["retain_zero_count_categories"]
        ),
    )
    available_fields = {field.name() for field in layer.fields()}
    comment_fields = {
        field
        for record in records
        for field in record.get("__COMMENT_FIELDS__", set())
    }
    imb_review_expression = (
        imb_review_filter_expression(available_fields, FIELD_NAME_ALIASES)
        if layer.name() == "IMB" else ""
    )
    root = QgsRuleBasedRenderer.Rule(None)
    parents = {}
    for entry in entries:
        expression = resolve_qgis_filter_expression(
            str(entry["filter_expression"]),
            available_fields,
            FIELD_NAME_ALIASES,
            comment_fields,
        )
        if entry.get("is_parent"):
            parent_label = str(entry["label"])
            parents[parent_label] = QgsRuleBasedRenderer.Rule(
                None, filterExp=expression, label=parent_label,
            )
            root.appendChild(parents[parent_label])
            continue
        target = root
        parent_label = str(entry.get("parent_label") or "")
        if parent_label:
            if parent_label not in parents:
                parents[parent_label] = QgsRuleBasedRenderer.Rule(
                    None, filterExp="TRUE", label=parent_label,
                )
                root.appendChild(parents[parent_label])
            target = parents[parent_label]
        target.appendChild(QgsRuleBasedRenderer.Rule(
            _catalog_symbol(
                layer,
                dict(entry["spec"]),
                imb_review_expression=imb_review_expression,
            ),
            filterExp=expression,
            label=str(entry["label"]),
        ))
    layer.setRenderer(QgsRuleBasedRenderer(root))
    return entries


def _default_style(layer: QgsVectorLayer) -> None:
    """Apply the shared eight-layer legend without drawing-name branches."""
    _catalog_renderer(layer)
    if layer.name() in {"CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO"}:
        layer.setLabelsEnabled(False)
        return
    label_field = point_label_expression(
        layer.name(),
        layer.featureCount(),
        {field.name() for field in layer.fields()},
        FIELD_NAME_ALIASES,
    )
    point_priorities = LEGEND_CATALOG["display"]["point_label_priorities"]
    show_expression = point_label_show_expression(
        layer.name(), layer.featureCount(), label_field,
    )
    minimum_label_scale = point_label_minimum_scale(
        layer.name(), layer.featureCount(),
    )
    if layer.name() == "BOITE":
        _label(
            layer, label_field, size=7.9, color="#084BC4",
            outside=True, bold=True, priority=point_priorities["BOITE"],
            show_expression=show_expression,
            max_labels=0,
            minimum_scale=minimum_label_scale,
        )
    elif layer.name() == "SITE":
        _label(
            layer, label_field, size=8.4, color="#8A1018",
            outside=True, bold=True, priority=point_priorities["SITE"],
            show_expression=show_expression,
            max_labels=0,
            minimum_scale=minimum_label_scale,
        )
    elif layer.name() == "PTECH":
        _label(
            layer, label_field, size=8.0, color="#30343B",
            outside=True, italic=True, priority=point_priorities["PTECH"],
            show_expression=show_expression,
            max_labels=0,
            minimum_scale=minimum_label_scale,
        )
    elif layer.name() == "IMB":
        _label(
            layer, label_field, size=7.4, color="#30343B",
            outside=True, priority=point_priorities["IMB"],
            show_expression=show_expression,
            max_labels=0,
            minimum_scale=minimum_label_scale,
        )
    else:
        _label(
            layer, label_field, size=7.4, color="#30343B",
            outside=True, priority=4,
            show_expression=show_expression,
            max_labels=0,
            minimum_scale=minimum_label_scale,
        )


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
    node.setCustomProperty(
        "showFeatureCount",
        bool(LEGEND_CATALOG["display"]["show_feature_counts"]),
    )
    return layer


def _add_xyz(
    project: QgsProject,
    name: str,
    url: str,
    visible: bool,
    attribution: str = "",
    attribution_url: str = "",
    max_zoom: int = 20,
    referer: str = "",
) -> QgsRasterLayer | None:
    # XYZ URLs are nested inside the WMS provider URI.  Encode their query
    # separators/placeholders so they cannot be parsed as provider parameters,
    # and declare Web Mercator explicitly as recommended by the QGIS cookbook.
    encoded_url = quote(url, safe=":/")
    uri = (
        f"type=xyz&url={encoded_url}&zmin=0&zmax={max_zoom}"
        "&crs=EPSG3857&tilePixelRatio=0"
    )
    if referer:
        uri += f"&referer={quote(referer, safe=':/')}"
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
    project_instance: QgsProject | None = None,
) -> dict:
    _apply_gpkg_field_definitions(gpkg)
    # The CLI uses the singleton.  QGIS plugins can inject a standalone
    # QgsProject, build the exact same portable QGZ without mutating the user's
    # current session, and open that QGZ only after it has passed reload checks.
    project = project_instance or QgsProject.instance()
    project.clear()
    # A template delivery must remain portable when the entire project folder
    # is copied.  The QGZ therefore stores relative references to Shape/*.shp.
    try:
        project.setFilePathStorage(Qgis.FilePathType.Relative)
    except (AttributeError, TypeError):
        pass
    profile = _profile_for(gpkg, profile)
    value_domains = load_profile_value_maps(PROJECT_ROOT, profile)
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
    configured_value_maps: list[str] = []
    missing_value_map_fields: list[str] = []
    for name in BUSINESS_ORDER:
        layer = _add_layer(
            project, gpkg, name, root, visible=True, shape_dir=shape_dir
        )
        if layer:
            _default_style(layer)
            # Empty Shapefile headers report a zero extent. Keep the required
            # eight layers, but do not let empty layers drag the GUI full-view
            # extent to (0, 0) for an unreferenced engineering drawing.
            if layer.featureCount() == 0:
                root.findLayer(layer.id()).setItemVisibilityChecked(False)
            _clear_display_aliases(layer)
            _configure_attribute_table(layer)
            applied, missing = _configure_editor_value_maps(layer, value_domains)
            configured_value_maps.extend(applied)
            missing_value_map_fields.extend(missing)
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
            "https://mt1.google.com/vt/lyrs=y&x={x}&y={y}&z={z}",
            visible=False,
            attribution="Google",
            attribution_url="https://www.google.com/help/terms_maps/",
            max_zoom=19,
            referer="https://www.google.com/",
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
    if profile == "generic":
        # Newly admitted drawings have no reviewed operational-core contract.
        # Include real line endpoints, which can extend beyond the last pole.
        extent_layers = [layer for layer in visible_layers if layer.featureCount() > 0]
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
        write_value_domain_snapshot(
            value_domains, shape_dir / "qgis_value_domains.csv"
        )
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
    location_project = build_location_project(gpkg.parent.parent)
    return {
        "read_ok": ok,
        "location_project": location_project,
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
        "value_map_count": len(configured_value_maps),
        "value_map_fields": configured_value_maps,
        "missing_value_map_fields": missing_value_map_fields,
        "unresolved_value_domains": {
            f"{layer}.{field}": domain
            for (layer, field), domain in value_domains.unresolved.items()
        },
    }


def build_location_project(delivery: Path):
    """A separate map for named streets and provisional reference-frame views.

    Never attach an EPSG to local business layers just to enable a basemap.
    """
    from qgis.core import QgsRectangle
    source=delivery/'audit/location-context.geojson'
    if not source.is_file():return None
    area=json.loads((delivery/'audit/source-area.json').read_text(encoding='utf8'))['matches'][0]
    output=delivery/'Location.qgz';project=QgsProject();project.setFileName(str(output))
    project.setTitle(area['name']+' · 街区定位与源参照候选')
    project.setCrs(QgsCoordinateReferenceSystem('EPSG:3857'))
    specs=[(source,'源地名确认的街区/路口','#176b86')]
    roads=delivery/'audit/location-streets.geojson'
    if roads.is_file():specs.append((roads,'OSM 道路快照','#909da8'))
    versions=delivery/'audit/location-map-versions.json'
    if versions.is_file():
        for row in json.loads(versions.read_text(encoding='utf8'))['versions']:
            specs.append((delivery/'audit'/row['path'],
                '源参照恢复候选 / '+row['crs_name'],'#d97720'))
    candidate_seen=False
    for path,name,color in specs:
        layer=QgsVectorLayer(str(path),name,'ogr')
        if not layer.isValid():raise ValueError('定位图层无效: '+str(path))
        layer.setReadOnly(True);layer.setCustomProperty('FiberWeave/data_role','LOCATION_CONTEXT_NOT_SURVEY')
        if layer.geometryType()==1:
            symbol=QgsLineSymbol.createSimple({'line_color':color,'line_width':'0.55',
                'line_style':'dash' if '候选' in name else 'solid'})
        elif layer.geometryType()==2:
            symbol=QgsFillSymbol.createSimple({'color':'23,107,134,40','outline_color':color,'outline_width':'0.7'})
        else:symbol=QgsMarkerSymbol.createSimple({'name':'circle','color':color,'size':'4'})
        layer.renderer().setSymbol(symbol)
        if path==roads and layer.fields().indexFromName('name')>=0:
            labels=QgsPalLayerSettings();labels.fieldName='name'
            labels.placement=QgsPalLayerSettings.Line
            fmt=QgsTextFormat();fmt.setFont(QFont('Microsoft YaHei'));fmt.setSize(9)
            buffer=QgsTextBufferSettings();buffer.setEnabled(True);buffer.setSize(.7);buffer.setColor(QColor('white'))
            fmt.setBuffer(buffer);labels.setFormat(fmt)
            layer.setLabeling(QgsVectorLayerSimpleLabeling(labels));layer.setLabelsEnabled(True)
        project.addMapLayer(layer)
        if '候选' in name:
            project.layerTreeRoot().findLayer(layer.id()).setItemVisibilityChecked(not candidate_seen)
            candidate_seen=True
    west,south,east,north=area['bbox_wgs84']
    extent=QgsCoordinateTransform(QgsCoordinateReferenceSystem('EPSG:4326'),project.crs(),project).transformBoundingBox(QgsRectangle(west,south,east,north))
    if versions.is_file():
        candidate=next((l for l in project.mapLayers().values() if '候选' in l.name()),None)
        if candidate:
            extent=QgsCoordinateTransform(candidate.crs(),project.crs(),project).transformBoundingBox(candidate.extent());extent.scale(1.3)
    project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(extent,project.crs()))
    project.setCustomVariables({'fiberweave_location_role':'CONTEXT_AND_CANDIDATES','fiberweave_source_crs_inferred':False})
    if not project.write():raise ValueError('无法写出街区定位工程')
    check=QgsProject()
    if not check.read(str(output)) or any(not l.isValid() for l in check.mapLayers().values()):
        raise ValueError('街区定位工程重新打开失败')
    count=len(check.mapLayers());check.clear();project.clear()
    return {'path':str(output),'passed':True,'layers':count,'formal_geometry_modified':False}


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

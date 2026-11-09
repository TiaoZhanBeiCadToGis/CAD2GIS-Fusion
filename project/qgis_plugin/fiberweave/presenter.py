"""Build and open the canonical eight-layer QGIS delivery project.

The plugin deliberately delegates project construction to
``scripts/build_qgis_project.py``. This keeps the desktop workflow identical
to the command-line template delivery: CRS, layer order, QML/QMD, labels,
default extent and basemaps all have one implementation.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import sqlite3
from contextlib import closing
from urllib.parse import parse_qs, parse_qsl, urlencode

from qgis.core import (
    QgsCoordinateTransform, QgsProject, QgsRectangle, QgsVectorLayer,
    QgsWkbTypes, QgsFillSymbol, QgsLineSymbol, QgsMarkerSymbol,
    QgsSingleSymbolRenderer,
)

from .bootstrap import resolve_engine_root


BUSINESS_ORDER = [
    "PTECH", "SITE", "IMB", "BOITE",
    "INFRASTRUCTURE", "CABLE", "ZPM", "ZNRO",
]
SATELLITE_LAYER = "Google Satellite Hybrid"
STREET_LAYER = "OpenStreetMap"
ESRI_LAYER = "Esri World Imagery"
ESRI_XYZ_URL = 'https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'
ESRI_MAX_ZOOM = 18


def is_canonical_esri_layer(layer) -> bool:
    if layer.providerType() != 'wms':
        return False
    parameters = parse_qs(layer.source())
    return parameters.get('type') == ['xyz'] and parameters.get('url') == [ESRI_XYZ_URL]


def repair_esri_layer(layer) -> bool:
    """Repair only the standard online service; retain layer identity/style."""
    if not is_canonical_esri_layer(layer):
        return False
    parameters = parse_qsl(layer.source(), keep_blank_values=True)
    try:
        zoom = int(dict(parameters).get('zmax', '0'))
    except ValueError:
        return False
    raw_url = next((part[4:] for part in layer.source().split('&') if part.startswith('url=')), '')
    encoded_scheme = raw_url.lower().startswith(('https%3a', 'http%3a'))
    if zoom <= ESRI_MAX_ZOOM and not encoded_scheme:
        return False
    opacity = layer.opacity()
    uri = urlencode([(key, str(min(zoom, ESRI_MAX_ZOOM)) if key == 'zmax' else value)
                     for key, value in parameters], safe=':/')
    layer.setDataSource(uri, layer.name(), 'wms')
    layer.setOpacity(opacity)
    layer.setCustomProperty('fiberweave/native_max_zoom', ESRI_MAX_ZOOM)
    layer.triggerRepaint()
    return True


def _load_style_module(engine_root: Path):
    path = engine_root / "scripts" / "build_qgis_project.py"
    if not path.is_file():
        raise RuntimeError(f"共享 QGIS 工程构建器不存在: {path}")
    if str(engine_root) not in sys.path:
        sys.path.insert(0, str(engine_root))
    spec = importlib.util.spec_from_file_location("tracenet_qgis_style_builder", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载共享 QGIS 工程构建器: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _delivery_gpkg(payload: dict) -> Path:
    output_dir = Path(str(payload.get("output_dir") or "")).resolve()
    candidates = [
        output_dir / item
        for item in payload.get("output_files", [])
        if str(item).lower().endswith(".gpkg")
        and "/review/" not in f"/{str(item).replace('\\', '/').lower()}/"
    ]
    preferred = [path for path in candidates if path.parent.name.lower() == "gpkg"]
    candidates = preferred or candidates
    if not candidates:
        candidates = sorted((output_dir / "gpkg").glob("*.gpkg"))
    if not candidates:
        raise RuntimeError("转换结果中没有可加载的 GeoPackage")
    if len(candidates) > 1:
        candidates.sort(
            key=lambda path: (path.stat().st_size if path.exists() else 0),
            reverse=True,
        )
    return candidates[0]


def _drawing_profile(payload: dict) -> str:
    stats = payload.get("stats") if isinstance(payload.get("stats"), dict) else {}
    profile = str(stats.get("drawing_profile") or "generic").lower()
    return profile if profile in {"morocco", "indonesia"} else "generic"


def _project_paths(payload: dict, gpkg: Path) -> tuple[Path, Path]:
    output_dir = Path(str(payload.get("output_dir") or gpkg.parent.parent)).resolve()
    input_stem = Path(str(payload.get("input_path") or gpkg.stem)).stem
    shape_dir = output_dir / "Shape"
    shape_dir.mkdir(parents=True, exist_ok=True)
    return (
        shape_dir / f"{input_stem}_FiberWeave.qgz",
        output_dir / f"{input_stem}_FiberWeave_preview.png",
    )


def _open_standard_project(qgz: Path, iface) -> None:
    project = QgsProject.instance()
    project.clear()
    if not project.read(str(qgz)):
        raise RuntimeError(f"QGIS 无法打开标准工程: {qgz}")
    locate_delivery(iface)


def load_delivery(
    payload: dict,
    iface,
    engine_root: str | None = None,
    *,
    basemap_mode: str = "auto",
    open_project: bool = True,
) -> dict:
    """Build the canonical QGZ and optionally open it in QGIS Desktop."""

    gpkg = _delivery_gpkg(payload)
    if not gpkg.is_file():
        raise RuntimeError(f"GeoPackage 不存在: {gpkg}")
    root = resolve_engine_root(engine_root)
    style_module = _load_style_module(root)
    qgz, preview = _project_paths(payload, gpkg)
    profile = _drawing_profile(payload)

    # Build in an isolated project first. A failed style/basemap/reload check
    # must not partially replace the operator's current QGIS session.
    isolated_project = QgsProject()
    result = style_module.build(
        gpkg,
        qgz,
        preview,
        profile=profile,
        basemap_mode=basemap_mode,
        shape_dir=qgz.parent,
        project_instance=isolated_project,
    )
    if not result.get("read_ok") or result.get("invalid_layers"):
        raise RuntimeError(
            "标准 QGIS 工程回读失败: "
            + ", ".join(result.get("invalid_layers") or ["unknown"])
        )
    if open_project:
        _open_standard_project(qgz, iface)

    return {
        "group": qgz.stem,
        "gpkg": str(gpkg),
        "qgz": str(qgz),
        "preview": str(preview),
        "loaded_layers": [
            name for name in BUSINESS_ORDER
            if name in result.get("root_children", [])
        ],
        "basemaps": list(result.get("basemaps_added") or []),
        "project_crs": result.get("project_crs"),
        "profile": profile,
        "opened": bool(open_project),
        "warnings": [],
    }


def locate_delivery(iface) -> bool:
    """Zoom to the canonical business extent in the project's canvas CRS."""

    project = QgsProject.instance()
    canvas = iface.mapCanvas()
    if project.crs().isValid():
        canvas.setDestinationCrs(project.crs())
    extent = project.viewSettings().defaultViewExtent()
    if extent is None or extent.isEmpty():
        return False
    extent_crs = extent.crs()
    if (
        extent_crs.isValid()
        and project.crs().isValid()
        and extent_crs != project.crs()
    ):
        extent = QgsCoordinateTransform(
            extent_crs, project.crs(), project
        ).transformBoundingBox(extent)
    canvas.setExtent(extent)
    canvas.refresh()
    return True


def load_conversion_review(payload: dict, iface) -> list:
    """Show conversion candidates read-only, separate from the eight business layers."""
    output = Path(payload["output_dir"]).resolve()
    project = QgsProject.instance()
    prepared = []
    for gpkg in sorted((output / "review").glob("*.gpkg")):
        with closing(sqlite3.connect(gpkg.as_uri() + "?mode=ro", uri=True)) as connection:
            names = [row[0] for row in connection.execute(
                "SELECT table_name FROM gpkg_contents WHERE data_type='features'"
            )]
        for name in names:
            layer = QgsVectorLayer(f"{gpkg}|layername={name}", f"待复核 · {name}", "ogr")
            if not layer.isValid():
                raise RuntimeError(f"无法读取复核层: {name}")
            if not layer.featureCount():
                continue
            if not layer.crs().isValid() and project.crs().isValid():
                raise RuntimeError("复核坐标系未知，请先打开本次生成的无坐标系工程，再查看复核层")
            layer.setReadOnly(True)
            layer.setCustomProperty("TraceNet/data_role", "REVIEW_CANDIDATE")
            # Provider defaults can fill a whole candidate zone opaquely and
            # conceal the formal cable network underneath it.
            if layer.geometryType() == QgsWkbTypes.PolygonGeometry:
                symbol = QgsFillSymbol.createSimple({
                    "style": "no", "outline_color": "208,129,39,220",
                    "outline_style": "dash", "outline_width": "0.35",
                })
            elif layer.geometryType() == QgsWkbTypes.LineGeometry:
                symbol = QgsLineSymbol.createSimple({"line_color": "208,129,39,220", "line_style": "dash", "line_width": "0.35"})
            else:
                symbol = QgsMarkerSymbol.createSimple({"name": "diamond", "color": "255,255,255,0", "outline_color": "208,129,39,220", "size": "2.5"})
            layer.setRenderer(QgsSingleSymbolRenderer(symbol))
            prepared.append(layer)
    if not prepared:
        return []
    group_name = f"转换复核（非正式交付） · {output.name}"
    group = project.layerTreeRoot().findGroup(group_name)
    if group is None:
        group = project.layerTreeRoot().insertGroup(0, group_name)
    extent = QgsRectangle()
    extent.setMinimal()
    existing = {node.layer().source() for node in group.findLayers()}
    for layer in prepared:
        bounds = layer.extent()
        if layer.crs().isValid() and project.crs().isValid() and layer.crs() != project.crs():
            bounds = QgsCoordinateTransform(layer.crs(), project.crs(), project).transformBoundingBox(bounds)
        extent.combineExtentWith(bounds)
        if layer.source() not in existing:
            project.addMapLayer(layer, False)
            group.addLayer(layer)
    if not extent.isEmpty():
        extent.scale(1.1)
        iface.mapCanvas().setExtent(extent)
    iface.mapCanvas().refresh()
    return prepared


def set_basemap(iface, mode: str) -> str:
    """Switch between canonical street/satellite layers without changing data."""

    requested = str(mode or "").lower()
    if requested not in {"street", "satellite", "esri", "off"}:
        raise ValueError(f"未知底图模式: {mode}")
    project = QgsProject.instance()
    if requested != "off":
        restore_basemaps(project)
    nodes = {
        node.layer().name(): node
        for node in project.layerTreeRoot().findLayers()
        if node.layer() is not None
    }
    if ESRI_LAYER not in nodes:
        existing = next((node for node in nodes.values() if is_canonical_esri_layer(node.layer())), None)
        if existing is not None:
            nodes[ESRI_LAYER] = existing
    required = {"satellite": SATELLITE_LAYER, "esri": ESRI_LAYER, "street": STREET_LAYER}.get(requested)
    if requested != "off" and required not in nodes:
        raise RuntimeError("工程没有底图层；请确认 CAD 具有可靠 CRS 后重新转换")
    for name in (SATELLITE_LAYER, ESRI_LAYER, STREET_LAYER):
        node = nodes.get(name)
        if node is not None:
            visible = requested != "off" and name == required
            node.setItemVisibilityChecked(visible)
            node.layer().triggerRepaint()
    iface.mapCanvas().refresh()
    return required if requested != "off" else "底图已关闭"


def restore_basemaps(project) -> list:
    """Repair an existing georeferenced project without reconversion or duplicates."""
    if not project.crs().isValid():
        raise ValueError('工程坐标系尚未确认，不能叠加在线地理底图。')
    business = [l for l in project.mapLayers().values() if isinstance(l, QgsVectorLayer)
                and (l.name() in BUSINESS_ORDER or l.customProperty('fiberweave/edit_role', '') in BUSINESS_ORDER)]
    if business and any(not l.crs().isValid() for l in business):
        raise ValueError('业务图层包含未知坐标系，请先确认 CRS。')
    for layer in project.mapLayers().values():
        repair_esri_layer(layer)
    names = {l.name() for l in project.mapLayers().values()}
    existing_esri = any(is_canonical_esri_layer(layer) for layer in project.mapLayers().values())
    builder = _load_style_module(resolve_engine_root())
    specs = (
        (SATELLITE_LAYER, 'https://mt1.google.com/vt/lyrs=y&x={x}&y={y}&z={z}',
         'Google', 'https://www.google.com/help/terms_maps/', 'https://www.google.com/'),
        (ESRI_LAYER, ESRI_XYZ_URL,
         'Esri, Maxar, Earthstar Geographics and GIS User Community', 'https://www.esri.com/en-us/legal/terms/data-attributions', ''),
        (STREET_LAYER, 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
         '© OpenStreetMap contributors', 'https://www.openstreetmap.org/copyright', ''),
    )
    added = []
    for name, url, attribution, attribution_url, referer in specs:
        if name not in names and not (name == ESRI_LAYER and existing_esri):
            layer = builder._add_xyz(project, name, url, visible=False,
                attribution=attribution, attribution_url=attribution_url,
                max_zoom=ESRI_MAX_ZOOM if name == ESRI_LAYER else 19, referer=referer)
            if layer is None:
                raise RuntimeError(f'{name} 底图层创建失败。')
            layer.setCustomProperty('fiberweave/basemap', True)
            added.append(name)
    return added

# -*- coding: utf-8 -*-
"""
output_writer.py — GIS 输出层（层5）

参照标准：
  [STD-18] 双层结构输出（固定字段 + JSON 兜底字段）
  [STD-10] JSON 兜底字段（CAD_XDATA / BLOCK_ATTRS / TEXT_LABELS）
  [STD-04] SOURCE_FILE 全链路溯源
  [STD-01] HANDLE 唯一标识
  [STD-08] ORIENTATION 方向角

主入口 write_output() 按格式分发：
  - geojson : GeoJSON FeatureCollection（WGS84）
  - gpkg    : GeoPackage（多图层）
  - shapefile : ESRI Shapefile（字段名截断警告）
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from .exceptions import OutputError
from .models import CADPrimitive, GISFeature, SemanticResult

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────
# 构建 GISFeature [STD-18]
# ──────────────────────────────────────────────────────────────

def build_gis_feature(
    prim: CADPrimitive,
    sem_result: Optional[SemanticResult] = None,
    text_labels: Optional[List[str]] = None,
    source_crs: Optional[int] = None,
) -> GISFeature:
    """CADPrimitive + SemanticResult → GISFeature [STD-18]

    Args:
        prim: 解析+预处理后的图元
        sem_result: 语义映射结果；为 None 时用"未分类"兜底（confidence=0）
        text_labels: 关联的文字标注列表（来自 annotation_processor）
        source_crs: 声明的源坐标系 EPSG（null=沿用输入原坐标，透传不声明）

    双层结构：
      - 固定字段：FEATURE_TYPE/STANDARD_CODE/EXT_CODE/LAYER/HANDLE/
                   SOURCE_FILE/CONFIDENCE/ORIENTATION/CATEGORY_TYPE/INSTANCE_ID/
                   SOURCE_CRS
      - 语义属性：sem_result.attributes → fixed_props
      - JSON 兜底：CAD_XDATA / BLOCK_ATTRS / TEXT_LABELS
    """
    if sem_result is None:
        sem_result = SemanticResult(
            handle=prim.handle,
            feature_type="未分类",
            standard_code="",
            confidence=0.0,
            source="RULE",
        )

    feat = GISFeature(
        handle=prim.handle,
        feature_type=sem_result.feature_type,
        standard_code=sem_result.standard_code,
        ext_code=sem_result.ext_code,
        geometry=prim.geometry,
        layer=(sem_result.attributes.get("OUTPUT_LAYER")
               if sem_result and sem_result.attributes.get("OUTPUT_LAYER")
               else prim.layer),
        source_file=prim.source_file,
        confidence=sem_result.confidence,
        orientation=prim.orientation,
        category_type=sem_result.category_type,
        instance_id=prim.instance_code,  # INSTANCE_CODE(INSERT 路径提取;TEXT 路径由 stage3b 兜底)
        source_crs=source_crs,
    )

    # 语义属性 → fixed_props
    feat.fixed_props = dict(sem_result.attributes) if sem_result.attributes else {}

    # JSON 兜底字段 [STD-10]
    feat.cad_xdata_json = _safe_json(prim.xdata)
    feat.block_attrs_json = _safe_json(prim.block_attrs)
    feat.text_labels_json = json.dumps(
        text_labels or ([prim.text_content] if prim.text_content else []),
        ensure_ascii=False,
    )

    return feat


def _safe_json(obj: Any) -> str:
    """安全序列化为 JSON 字符串（兜底空对象）"""
    if not obj:
        return "{}"
    try:
        return json.dumps(obj, ensure_ascii=False, default=str)
    except Exception:
        return "{}"


# ──────────────────────────────────────────────────────────────
# GeoDataFrame 构建
# ──────────────────────────────────────────────────────────────

# 固定字段顺序（与 GISFeature.to_geojson_properties 一致）[STD-18]
_FIXED_FIELD_ORDER = [
    "FEATURE_TYPE", "STANDARD_CODE", "EXT_CODE", "LAYER", "HANDLE",
    "SOURCE_FILE", "CONFIDENCE", "ORIENTATION", "CATEGORY_TYPE", "INSTANCE_ID",
    "SOURCE_CRS",
]

# Empty standard layers still need a useful business schema.  Otherwise QGIS
# opens a completely blank attribute table and users cannot distinguish
# "this drawing has zero objects of this class" from "the converter lost the
# fields".  String widths remain driver-managed in GeoPackage by design.
_EMPTY_LAYER_SCHEMA = {
    "FEATURE_TYPE": "object",
    "STANDARD_CODE": "object",
    "EXT_CODE": "Int64",
    "LAYER": "object",
    "HANDLE": "object",
    "SOURCE_FILE": "object",
    "CONFIDENCE": "float64",
    "ORIENTATION": "float64",
    "CATEGORY_TYPE": "object",
    "INSTANCE_ID": "object",
    "SOURCE_CRS": "Int64",
    "CODE": "object",
    "DISPLAY_LABEL": "object",
    "LABEL_SOURCE": "object",
    "LABEL_CONFIDENCE": "float64",
    "SEMANTIC_STATUS": "object",
    "TYPE": "object",
    "ORIGINAL_ID": "object",
    "CAPACITE": "float64",
    "ORIGINE": "object",
    "EXTREMITE": "object",
    "SOURCE_CABLE": "object",
    "CAD_XDATA": "object",
    "BLOCK_ATTRS": "object",
    "TEXT_LABELS": "object",
}


def _load_morocco_template_schema() -> Dict[str, Dict[str, List[Any]]]:
    """Load the field model shared by the four supplied Morocco projects."""
    path = Path(__file__).resolve().parents[1] / "config" / "morocco_template_schema.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as ex:
        logger.warning("Morocco template schema unavailable: %s", ex)
        return {}


_MOROCCO_TEMPLATE_SCHEMA = _load_morocco_template_schema()

# Earlier processing stages and template-derived releases used several
# expanded/internal names.  Accept them as input, but always restore the
# competition workbook's exact names at the formal export boundary.
_OFFICIAL_FIELD_SOURCE_ALIASES = {
    "SITE": {"ADRESSSE": ("ADRESSE",)},
    "BOITE": {
        "TYPE_STRUCTURE": ("TYPE_STRUC",),
        "NB_LOGEMENT": ("NB_LOGEMENTS",),
        "NB_FIBRE_UTIL": ("NB_FIBRES_UTILISEES",),
        "NB_CASSETTES_MAX": ("NB_CASSETTES",),
        "ADRESSSE": ("ADRESSE",),
    },
    "PTECH": {"ADRESSSE": ("ADRESSE",)},
    "IMB": {
        "COMPLEMENT_NUM": ("COMPLEMENT_NUMERO",),
        "NB_LOC_TOT": ("NB_LOC_TOTAL",),
        "NUM_GESTIONNAIRE": ("NUM_GESTION",),
        "NB_ETAGE": ("NB_ETAGES",),
        "COL_MONTANTE": ("COLONNE_MONTANTE",),
        "SOUS_SOL_COMMUN": ("SOUS_SOL_CABLE",),
    },
    "CABLE": {
        "NB_FIBRE_UTIL": ("NB_FIBRES_UTILISEES",),
        "NB_FIBRE_DISP": ("NB_FIBRES_DISPONIBLES",),
        "TYPE_PROP": ("TYPE_PROPRIETE",),
    },
}

# The four supplied Morocco deliveries agree on this physical contract.  It is
# deliberately kept separate from the richer GeoPackage model: Shapefile is the
# portable/client-facing package, while GPKG retains CAD evidence and provenance.
_TEMPLATE_LAYER_GEOMETRY = {
    "SITE": "Point",
    "BOITE": "Point",
    "PTECH": "Point",
    "IMB": "Point",
    "CABLE": "LineString",
    "INFRASTRUCTURE": "LineString",
    "ZPM": "Polygon",
    "ZNRO": "Polygon",
}
_TEMPLATE_LAYER_ORDER = tuple(_TEMPLATE_LAYER_GEOMETRY)


def _apply_morocco_template_schema(gdf, layer_name: Optional[str]):
    """Add and populate the operational fields used by the references.

    Evidence/provenance columns are retained after the template columns.  We
    intentionally leave genuinely unavailable commercial/address values NULL,
    instead of manufacturing convincing-looking data.
    """
    import pandas as pd

    layer = (layer_name or "").upper()
    schema = _MOROCCO_TEMPLATE_SCHEMA.get(layer)
    if not schema:
        return gdf

    for name, (kind, _width, _precision) in schema.items():
        if name in gdf.columns:
            continue
        if kind == "integer":
            gdf[name] = pd.Series([pd.NA] * len(gdf), dtype="Int64")
        elif kind == "real":
            gdf[name] = pd.Series([float("nan")] * len(gdf), dtype="float64")
        else:
            gdf[name] = pd.Series([None] * len(gdf), dtype="object")

    if len(gdf):
        def fill_from(target: str, *sources: str) -> None:
            if target not in gdf.columns:
                return
            missing = gdf[target].isna() | (gdf[target].astype(str).str.strip() == "")
            for source in sources:
                if source not in gdf.columns:
                    continue
                values = gdf[source]
                usable = values.notna() & (values.astype(str).str.strip() != "")
                take = missing & usable
                gdf.loc[take, target] = values.loc[take]
                missing = gdf[target].isna() | (gdf[target].astype(str).str.strip() == "")

        for target, sources in _OFFICIAL_FIELD_SOURCE_ALIASES.get(layer, {}).items():
            fill_from(target, *sources)

        # Operational values are filled upstream by the auditable project
        # profile workflow.  The writer must never turn labels, semantic state,
        # CAD handles or row order into convincing-looking business values.

        if "COMMENT" in gdf.columns:
            # BOITE is a point Shapefile in the reference contract, whereas an
            # FDT/rack is an oriented area with several distinct cable ports.
            # Preserve its exact delivery-CRS footprint in COMMENT so QGIS can
            # render the CAD-sized rack while retaining a template-valid point
            # business geometry. Three decimals keep this below DBF's 254 chars.
            from shapely import wkt

            fdt_identity = pd.Series(False, index=gdf.index)
            for identity_field in ("TYPE", "ORIGINAL_TYPE", "EQUIPMENT_TYPE"):
                if identity_field in gdf.columns:
                    fdt_identity |= gdf[identity_field].astype(str).str.upper().isin({"FDT", "RACK"})
            fdt_polygons = (
                fdt_identity
                & gdf.geometry.geom_type.isin(["Polygon", "MultiPolygon"])
            )
            if fdt_polygons.any():
                # Geographic delivery coordinates require nanodegree precision
                # (millimetre/centimetre scale); projected metric CRSs only need
                # millimetres. Using 3 decimals for EPSG:4326 would collapse the
                # entire rack polygon to a single coordinate.
                rounding_precision = (
                    9 if gdf.crs is not None and gdf.crs.is_geographic else 3
                )
                gdf.loc[fdt_polygons, "COMMENT"] = gdf.loc[
                    fdt_polygons, "geometry"
                ].apply(
                    lambda geometry: "FDT_WKT=" + wkt.dumps(
                        geometry,
                        rounding_precision=rounding_precision,
                        trim=True,
                    )
                )

            # IMB keeps the strict Morocco Point contract.  Its building cell
            # is evidence rather than business geometry and is reconstructed
            # by the QGIS Geometry Generator from this compact WKT payload.
            if "BUILDING_FOOTPRINT_WKT" in gdf.columns:
                footprints = gdf["BUILDING_FOOTPRINT_WKT"].fillna("").astype(str).str.strip()
                has_footprint = footprints.str.upper().str.startswith(("POLYGON", "MULTIPOLYGON"))
                if has_footprint.any():
                    def compact_imb_wkt(value: str) -> str:
                        # DBF strings are capped at 254 characters. Eight
                        # decimal degrees retains roughly millimetre precision
                        # while keeping ordinary building cells parseable.
                        try:
                            value = wkt.dumps(
                                wkt.loads(value), rounding_precision=8, trim=True,
                            )
                        except Exception:
                            pass
                        return "IMB_WKT=" + value

                    gdf.loc[has_footprint, "COMMENT"] = footprints.loc[
                        has_footprint
                    ].apply(compact_imb_wkt)

            def evidence_comment(row) -> str:
                parts = []
                for field, label in (
                    ("LABEL_SOURCE", "LABEL_SOURCE"),
                    ("LABEL_CONFIDENCE", "LABEL_CONFIDENCE"),
                    ("SEMANTIC_STATUS", "SEMANTIC_STATUS"),
                ):
                    value = row.get(field)
                    if value is not None and str(value).strip() not in ("", "nan", "<NA>"):
                        parts.append(f"{label}={value}")
                return "; ".join(parts)
            comments = gdf.apply(evidence_comment, axis=1)
            missing = gdf["COMMENT"].isna() | (gdf["COMMENT"].astype(str).str.strip() == "")
            gdf.loc[missing, "COMMENT"] = comments.loc[missing]

    # The attribute table now opens in the same business-first order as the
    # references, with CAD evidence following rather than obscuring it.
    ordered = [name for name in schema if name in gdf.columns]
    ordered += [name for name in gdf.columns if name not in ordered and name != "geometry"]
    return gdf[ordered + ["geometry"]]


def _features_to_records(features: List[GISFeature]) -> List[Dict[str, Any]]:
    """GISFeature → dict 列表（固定字段在前 + 语义属性 + JSON兜底）"""
    records: List[Dict[str, Any]] = []
    for feat in features:
        props = feat.to_geojson_properties()
        # 排序：固定字段在前，其余按属性名
        ordered: Dict[str, Any] = {}
        for k in _FIXED_FIELD_ORDER:
            if k in props:
                ordered[k] = props.pop(k)
        # 语义属性（fixed_props 展开后的键）
        for k in sorted(props.keys()):
            if k not in ("CAD_XDATA", "BLOCK_ATTRS", "TEXT_LABELS"):
                ordered[k] = props[k]
        # JSON 兜底字段放最后
        ordered["CAD_XDATA"] = props.get("CAD_XDATA", "{}")
        ordered["BLOCK_ATTRS"] = props.get("BLOCK_ATTRS", "{}")
        ordered["TEXT_LABELS"] = props.get("TEXT_LABELS", "[]")
        ordered["geometry"] = feat.geometry
        records.append(ordered)
    return records


def _to_geodataframe(
    features: List[GISFeature],
    crs: Optional[int] = None,
    layer_name: Optional[str] = None,
):
    """GISFeature 列表 → GeoDataFrame（供 GeoPandas 写出）"""
    try:
        import geopandas as gpd
    except ImportError as ex:
        raise OutputError(f"geopandas 未安装: {ex}")

    records = _features_to_records(features)
    if not records:
        # Preserve a consistent schema even when the source contains no
        # evidence for this business class.  GeoPackage string length 0 means
        # variable/unbounded text, not an empty value.
        import pandas as pd
        columns = {
            name: pd.Series(dtype=dtype)
            for name, dtype in _EMPTY_LAYER_SCHEMA.items()
        }
        gdf = gpd.GeoDataFrame(
            columns,
            geometry=gpd.GeoSeries([], dtype="geometry", crs=crs),
            crs=crs,
        )
        return _apply_morocco_template_schema(gdf, layer_name)

    gdf = gpd.GeoDataFrame(records, geometry="geometry", crs=crs)
    return _apply_morocco_template_schema(gdf, layer_name)


# ──────────────────────────────────────────────────────────────
# GeoJSON 输出 [STD-18]
# ──────────────────────────────────────────────────────────────

def write_geojson(
    features: List[GISFeature],
    output_path: str,
    source_crs: Optional[int] = None,
) -> str:
    """双层结构 GeoJSON 输出（固定字段 + JSON兜底）[STD-10][STD-18]

    透传策略：不强制 WGS84，按 source_crs 声明坐标系（null=沿用输入原坐标不声明），
    由甲方自主重投影适配。
    """
    os.makedirs(os.path.dirname(os.path.abspath(output_path)) or ".", exist_ok=True)

    if source_crs is None:
        logger.info("GeoJSON 输出未声明 CRS，沿用输入原坐标（透传，不重投影）")

    gdf = _to_geodataframe(features, crs=source_crs)
    try:
        gdf.to_file(output_path, driver="GeoJSON", encoding="utf-8")
    except Exception as ex:
        raise OutputError(f"GeoJSON 写入失败: {output_path} → {ex}")
    logger.info("GeoJSON 输出: %d 要素 → %s", len(features), output_path)
    return output_path


# ──────────────────────────────────────────────────────────────
# GeoPackage 输出 [STD-18]
# ──────────────────────────────────────────────────────────────

def write_gpkg(
    features: List[GISFeature],
    output_path: str,
    layer_name: str = "cad2gis",
    crs: Optional[int] = None,
) -> str:
    """GeoPackage 输出（单图层）[STD-18]"""
    os.makedirs(os.path.dirname(os.path.abspath(output_path)) or ".", exist_ok=True)
    gdf = _to_geodataframe(features, crs=crs)
    try:
        gdf.to_file(output_path, driver="GPKG", layer=layer_name, encoding="utf-8")
    except Exception as ex:
        raise OutputError(f"GPKG 写入失败: {output_path} → {ex}")
    logger.info("GPKG 输出: %d 要素 → %s (layer=%s)", len(features), output_path, layer_name)
    return output_path


# ──────────────────────────────────────────────────────────────
# 多图层 GeoPackage（按图层分组写出）[STD-18]
# ──────────────────────────────────────────────────────────────

def write_gpkg_by_layer(
    features: List[GISFeature],
    output_path: str,
    crs: Optional[int] = None,
    layer_map: Optional[Dict[str, str]] = None,
    strict_business_only: bool = False,
) -> str:
    """按图层分组写入 GeoPackage 多图层 [STD-18]

    每个图层名 → 一个 GPKG layer（图层名经 sanitize 适配 OGR 命名规范）。

    Args:
        layer_map: 原始 CAD 图层 → 标准 GIS 图层(IMB/SITE/...)映射。None 时按
            feat.layer 原始层分组(向后兼容)。按标准 8 层分组贴近赛方 golden 组织。
    """
    os.makedirs(os.path.dirname(os.path.abspath(output_path)) or ".", exist_ok=True)

    # 清理同名旧文件（GPKG 多次写同 layer 会报错）
    if os.path.exists(output_path):
        try:
            os.remove(output_path)
        except OSError:
            pass

    from .utils import sanitize_layer_name
    by_layer: Dict[str, List[GISFeature]] = {}
    lmap = layer_map or {}
    for feat in features:
        layer = lmap.get(feat.standard_code) or feat.layer or "unknown"
        by_layer.setdefault(layer, []).append(feat)

    # 即使本张图没有某类对象，也建立标准空图层，避免 QGIS 用户把“本图无该类”
    # 误读成“转换器丢失了该图层”。传入的 layer_map 与规则配置同源。
    for layer in set(lmap.values()):
        if layer:
            by_layer.setdefault(layer, [])

    for layer, feats in by_layer.items():
        gdf = _to_geodataframe(feats, crs=crs, layer_name=layer)
        if strict_business_only and layer in _MOROCCO_TEMPLATE_SCHEMA:
            business_fields = [
                field for field in _MOROCCO_TEMPLATE_SCHEMA[layer]
                if field in gdf.columns
            ]
            gdf = gdf.__class__(
                gdf[business_fields].copy(),
                geometry=gdf.geometry,
                crs=gdf.crs,
            )
        ogr_layer = sanitize_layer_name(layer) or "layer"
        try:
            if not len(gdf) and layer in _TEMPLATE_LAYER_GEOMETRY:
                # An empty GeoDataFrame carries no geometry instances from
                # which GDAL can infer a concrete type.  Without this explicit
                # contract, Fiona creates a generic GEOMETRY layer and QGIS
                # presents PTECH/ZNRO as table-like layers with no usable
                # point/polygon legend.  Keep the row count at zero; only the
                # spatial schema is declared.
                import pyogrio

                pyogrio.write_dataframe(
                    gdf,
                    output_path,
                    layer=ogr_layer,
                    driver="GPKG",
                    encoding="UTF-8",
                    geometry_type=_TEMPLATE_LAYER_GEOMETRY[layer],
                )
            else:
                gdf.to_file(
                    output_path, driver="GPKG", layer=ogr_layer, encoding="utf-8",
                )
        except Exception as ex:
            logger.warning("GPKG 图层 %s 写入失败: %s", ogr_layer, ex)

    logger.info("GPKG 多图层输出: %d 图层, %d 要素 → %s",
                len(by_layer), len(features), output_path)
    return output_path


# ──────────────────────────────────────────────────────────────
# 主入口
# ──────────────────────────────────────────────────────────────

def write_output(
    features: List[GISFeature],
    output_path: str,
    output_format: str = "geojson",
    source_crs: Optional[int] = None,
    layer_name: str = "cad2gis",
) -> str:
    """按格式分发输出 [STD-18]

    Args:
        features: GISFeature 列表
        output_path: 输出路径
        output_format: geojson / gpkg / shapefile
        source_crs: 源 CRS（仅 geojson 用于 WGS84 校验）
        layer_name: gpkg 图层名

    Returns:
        实际写入的路径
    """
    fmt = (output_format or "geojson").lower()

    if fmt == "geojson":
        return write_geojson(features, output_path, source_crs=source_crs)
    if fmt == "gpkg":
        return write_gpkg(features, output_path, layer_name=layer_name, crs=source_crs)
    if fmt in ("shapefile", "shp"):
        return _write_shapefile(features, output_path, crs=source_crs)

    raise OutputError(f"不支持的输出格式: {output_format}")


def _write_shapefile(
    features: List[GISFeature], output_path: str, crs: Optional[int] = None,
) -> str:
    """ESRI Shapefile 输出（字段名 >10 字符会被 OGR 截断，破坏双层结构）"""
    logger.warning(
        "Shapefile 字段名长度限制 10 字符，双层结构字段（如 STANDARD_CODE/CATEGORY_TYPE）"
        "将被截断，建议改用 GeoJSON 或 GeoPackage"
    )
    os.makedirs(os.path.dirname(os.path.abspath(output_path)) or ".", exist_ok=True)
    gdf = _to_geodataframe(features, crs=crs)
    try:
        gdf.to_file(output_path, driver="ESRI Shapefile", encoding="utf-8")
    except Exception as ex:
        raise OutputError(f"Shapefile 写入失败: {output_path} → {ex}")
    logger.info("Shapefile 输出: %d 要素 → %s", len(features), output_path)
    return output_path


# ──────────────────────────────────────────────────────────────
# 按标准 8 层分文件输出（贴近赛方 golden 组织）
# ──────────────────────────────────────────────────────────────

def write_shapefile_by_layer(
    features: List[GISFeature],
    out_dir: str,
    layer_map: Optional[Dict[str, str]] = None,
    crs: Optional[int] = None,
) -> str:
    """按标准 8 层写 Morocco-template ``Shape`` 交付目录。

    与四套参考交付一致，每次都生成 SITE/BOITE/PTECH/IMB/CABLE/
    INFRASTRUCTURE/ZPM/ZNRO 八组 ``.shp/.shx/.dbf/.prj/.cpg``。空层也会
    带完整业务字段和正确几何类型，因此 QGIS 中“0 条记录”不会被误解为
    丢层。Shapefile 只保留模板业务字段；完整 CAD 证据保留在 GeoPackage。

    参考模板的 BOITE 是点层。源图中的面状 FDT 在 Shape 交付中以面内代表
    点表示，原面几何仍原样保存在 GPKG，避免生成模板之外的
    ``BOITE_point``/``BOITE_polygon`` 文件。

    Args:
        out_dir: 输出目录（固定命名为 Shape/）
        layer_map: 原始 CAD 图层 → 标准 GIS 图层映射；None 时按 feat.layer 分组
        crs: 坐标系 EPSG（透传时 None）

    Returns:
        out_dir
    """
    os.makedirs(out_dir, exist_ok=True)
    lmap = layer_map or {}
    by_layer: Dict[str, List[GISFeature]] = {
        name: [] for name in _TEMPLATE_LAYER_ORDER
    }
    for feat in features:
        layer = (lmap.get(feat.standard_code) or feat.layer or "").upper()
        if layer in by_layer:
            by_layer[layer].append(feat)

    # Shapefile cannot store the reference model's mixed BOITE Point/Polygon
    # geometry. An FDT uses its source footprint centre as the point; its exact
    # polygon remains in COMMENT for invariant QGIS rendering.

    root = Path(out_dir)
    # Remove only converter-owned stale split files from earlier releases.
    for layer in _TEMPLATE_LAYER_ORDER:
        for stale in root.glob(f"{layer}_*.*"):
            if stale.is_file():
                stale.unlink()

    for layer in _TEMPLATE_LAYER_ORDER:
        _write_template_shapefile(
            by_layer[layer], root / f"{layer}.shp", layer, crs,
        )

    logger.info(
        "模板式 Shapefile 输出: 8 shp 组, %d 要素 → %s",
        len(features), out_dir,
    )
    return out_dir


def _group_by_geom_type(features: List[GISFeature]) -> Dict[str, List[GISFeature]]:
    """按几何类型分组，映射到 Shapefile 兼容的 3 类后缀。

    Shapefile 约束：一个文件只能存一种几何类型。
    Point/MultiPoint → _point, LineString/MultiLineString → _line,
    Polygon/MultiPolygon → _polygon。
    """
    groups: Dict[str, List[GISFeature]] = {}
    for feat in features:
        g = feat.geometry
        if g is None:
            continue
        gt = g.geom_type
        if gt in ("Point", "MultiPoint"):
            key = "point"
        elif gt in ("LineString", "MultiLineString", "LinearRing"):
            key = "line"
        elif gt in ("Polygon", "MultiPolygon"):
            key = "polygon"
        else:
            # 未知几何类型跳过，不写 shp
            logger.warning("图层 %s 含未知几何类型 %s，跳过", feat.layer, gt)
            continue
        groups.setdefault(key, []).append(feat)
    return groups


def _write_one_shapefile(
    features: List[GISFeature], shp_path: str, crs: Optional[int] = None,
) -> None:
    """写单个 Shapefile + .cpg（UTF-8 编码声明）"""
    gdf = _to_geodataframe(features, crs=crs)
    try:
        gdf.to_file(shp_path, driver="ESRI Shapefile", encoding="utf-8")
    except Exception as ex:
        # 不再静默吞异常——写 shp 失败是严重问题，抛 OutputError 终止
        raise OutputError(f"Shapefile 写入失败: {shp_path} → {ex}")
    # 手写 .cpg：OGR 写 shp 不一定生成 cpg，中文/法文值会乱码
    cpg_path = shp_path.replace(".shp", ".cpg")
    try:
        with open(cpg_path, "w", encoding="ascii") as f:
            f.write("UTF-8")
    except OSError:
        pass


def _write_template_shapefile(
    features: List[GISFeature],
    shp_path: Path,
    layer_name: str,
    crs: Optional[int],
) -> None:
    """Write one strict template layer, including a typed empty layer."""
    import geopandas as gpd
    import pyogrio
    from shapely.geometry import Point, Polygon

    geometry_type = _TEMPLATE_LAYER_GEOMETRY[layer_name]
    gdf = _to_geodataframe(features, crs=crs, layer_name=layer_name)

    def normalise(row):
        geometry = row.geometry
        if geometry is None or geometry.is_empty:
            return None
        if geometry_type == "Point":
            if geometry.geom_type == "Point":
                return geometry
            # The point represents the source rack centre. QGIS reconstructs
            # its exact polygon from COMMENT, avoiding single-port displacement.
            if str(row.get("TYPE") or "").upper() == "FDT":
                return geometry.centroid
            # Non-FDT template point layers use an interior representative.
            return geometry.representative_point()
        if geometry_type == "LineString":
            if geometry.geom_type == "LineString":
                return geometry
            if geometry.geom_type == "MultiLineString":
                return max(geometry.geoms, key=lambda part: part.length)
            return None
        if geometry.geom_type == "Polygon":
            return geometry
        if geometry.geom_type == "MultiPolygon":
            return max(geometry.geoms, key=lambda part: part.area)
        if geometry.geom_type in ("LineString", "LinearRing") and geometry.is_ring:
            return Polygon(geometry)
        return None

    if len(gdf):
        gdf = gdf.copy()
        gdf.geometry = gdf.apply(normalise, axis=1)
        gdf = gdf[gdf.geometry.notna()].copy()

    # The supplied Shape DBFs contain operational fields only.  Long source
    # names are intentionally laundered to the standard <=10 character DBF
    # names by OGR, just like the references (e.g. REF_PRODUIT -> REF_PRODUI).
    business_fields = [
        field for field in _MOROCCO_TEMPLATE_SCHEMA[layer_name]
        if field in gdf.columns
    ]
    gdf = gpd.GeoDataFrame(
        gdf[business_fields].copy(),
        geometry=gdf.geometry,
        crs=gdf.crs,
    )
    shp_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        pyogrio.write_dataframe(
            gdf,
            shp_path,
            driver="ESRI Shapefile",
            encoding="UTF-8",
            geometry_type=geometry_type,
        )
    except Exception as ex:
        raise OutputError(f"模板 Shapefile 写入失败: {shp_path} → {ex}")
    shp_path.with_suffix(".cpg").write_text("UTF-8", encoding="ascii")


def write_output_by_layer(
    features: List[GISFeature],
    out_dir: str,
    source_crs: Optional[int] = None,
    layer_map: Optional[Dict[str, str]] = None,
    base_name: Optional[str] = None,
) -> str:
    """按标准 8 层分文件，模板 Shape + GPKG 双格式并存。

    生成 ``out_dir/Shape``（固定 8 层 Shapefile）和
    ``out_dir/gpkg/<base>.gpkg``（完整证据多图层）。QMD/QML/QGZ 由
    ``scripts/build_qgis_project.py`` 写入同一 Shape 目录。

    Args:
        out_dir: 工程输出目录（data/output/<工程名>/）
        layer_map: standard_code → 标准 GIS 图层名映射(与规则引擎同源,
            避免 1:n 分流被塌缩;standard_code 为空则回退原始 CAD 图层名)
        base_name: GPKG 文件名（默认用 out_dir 的 basename）

    Returns:
        out_dir
    """
    os.makedirs(out_dir, exist_ok=True)
    base = base_name or os.path.basename(os.path.normpath(out_dir)) or "cad2gis"

    shp_dir = os.path.join(out_dir, "Shape")
    gpkg_dir = os.path.join(out_dir, "gpkg")
    audit_dir = os.path.join(out_dir, "audit")
    write_shapefile_by_layer(features, shp_dir, layer_map=layer_map, crs=source_crs)
    write_gpkg_by_layer(
        features, os.path.join(gpkg_dir, f"{base}.gpkg"),
        crs=source_crs, layer_map=layer_map, strict_business_only=True,
    )
    write_gpkg_by_layer(
        features, os.path.join(audit_dir, f"{base}-audit.gpkg"),
        crs=source_crs, layer_map=layer_map,
    )
    logger.info("按层分离输出: %d 要素 → %s (Shape/ + gpkg/ + audit/)",
                len(features), out_dir)
    return out_dir

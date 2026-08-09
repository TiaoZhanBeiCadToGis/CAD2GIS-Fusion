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
import warnings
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


def _to_geodataframe(features: List[GISFeature], crs: Optional[int] = None):
    """GISFeature 列表 → GeoDataFrame（供 GeoPandas 写出）"""
    try:
        import geopandas as gpd
    except ImportError as ex:
        raise OutputError(f"geopandas 未安装: {ex}")

    records = _features_to_records(features)
    if not records:
        # 空数据，仍构造一个空 GDF 保证文件可写
        return gpd.GeoDataFrame(geometry=[], crs=crs)

    gdf = gpd.GeoDataFrame(records, geometry="geometry", crs=crs)
    return gdf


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
        gdf = _to_geodataframe(feats, crs=crs)
        ogr_layer = sanitize_layer_name(layer) or "layer"
        try:
            gdf.to_file(output_path, driver="GPKG", layer=ogr_layer, encoding="utf-8")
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
    """按标准 8 层分组写 Shapefile（每层一组 .shp 文件）

    与赛方 golden 的 Shape/ 组织一致：每个图层一组 .shp/.shx/.dbf/.prj，
    额外手写 .cpg（UTF-8 编码声明，避免中/法文字段值乱码）。

    同层混合几何类型（如 BOITE 同时含 Point+Polygon）时自动拆成独立文件：
    BOITE_point.shp / BOITE_polygon.shp，避免 Shapefile 驱动报错丢层。

    Args:
        out_dir: 输出目录（shapefile/ 子夹）
        layer_map: 原始 CAD 图层 → 标准 GIS 图层映射；None 时按 feat.layer 分组
        crs: 坐标系 EPSG（透传时 None）

    Returns:
        out_dir
    """
    os.makedirs(out_dir, exist_ok=True)
    lmap = layer_map or {}
    by_layer: Dict[str, List[GISFeature]] = {}
    for feat in features:
        layer = lmap.get(feat.standard_code) or feat.layer or "unknown"
        by_layer.setdefault(layer, []).append(feat)

    for layer in set(lmap.values()):
        if layer:
            by_layer.setdefault(layer, [])

    from .utils import sanitize_layer_name

    total_files = 0
    split_layers: List[str] = []

    for layer, feats in by_layer.items():
        # GPKG 保留空标准层供 QGIS 展示；Shapefile 空层没有可读业务记录，
        # 不额外生成空的 _point/_line/_polygon 三件套。
        if not feats:
            continue
        base = sanitize_layer_name(layer) or "layer"
        # 按几何类型分组，Shapefile 每文件只支持一种几何类型
        by_geom = _group_by_geom_type(feats)
        if len(by_geom) == 1:
            # 单一类型，直接写 <layer>.shp
            _write_one_shapefile(feats, os.path.join(out_dir, f"{base}.shp"), crs)
            total_files += 1
        else:
            # 混合类型，拆成 <layer>_point / <layer>_line / <layer>_polygon
            warnings.warn(
                f"图层 {layer} 含混合几何类型 {sorted(by_geom.keys())}，"
                f"拆分为独立文件以免丢层"
            )
            split_layers.append(layer)
            for suffix, gdf_feats in by_geom.items():
                shp_path = os.path.join(out_dir, f"{base}_{suffix}.shp")
                _write_one_shapefile(gdf_feats, shp_path, crs)
                total_files += 1

    logger.info("Shapefile 按层输出: %d shp 组, %d 要素 → %s%s",
                total_files, len(features), out_dir,
                f" (混合几何拆分: {', '.join(split_layers)})" if split_layers else "")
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


def write_output_by_layer(
    features: List[GISFeature],
    out_dir: str,
    source_crs: Optional[int] = None,
    layer_map: Optional[Dict[str, str]] = None,
    base_name: Optional[str] = None,
) -> str:
    """按标准 8 层分文件，Shapefile + GPKG 双格式并存

    生成 out_dir/shapefile/（8 层 .shp 组）+ out_dir/gpkg/<base>.gpkg（多图层），
    两种格式都产出，贴近赛方 golden 组织，后期团队内部再取舍。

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

    shp_dir = os.path.join(out_dir, "shapefile")
    gpkg_dir = os.path.join(out_dir, "gpkg")
    write_shapefile_by_layer(features, shp_dir, layer_map=layer_map, crs=source_crs)
    write_gpkg_by_layer(
        features, os.path.join(gpkg_dir, f"{base}.gpkg"),
        crs=source_crs, layer_map=layer_map,
    )
    logger.info("按层双格式输出: %d 要素 → %s (shapefile/ + gpkg/)",
                len(features), out_dir)
    return out_dir

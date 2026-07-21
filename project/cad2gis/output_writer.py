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
) -> GISFeature:
    """CADPrimitive + SemanticResult → GISFeature [STD-18]

    Args:
        prim: 解析+预处理后的图元
        sem_result: 语义映射结果；为 None 时用"未分类"兜底（confidence=0）
        text_labels: 关联的文字标注列表（来自 annotation_processor）

    双层结构：
      - 固定字段：FEATURE_TYPE/STANDARD_CODE/EXT_CODE/LAYER/HANDLE/
                   SOURCE_FILE/CONFIDENCE/ORIENTATION/CATEGORY_TYPE/INSTANCE_ID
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
        layer=prim.layer,
        source_file=prim.source_file,
        confidence=sem_result.confidence,
        orientation=prim.orientation,
        category_type=sem_result.category_type,
        instance_id=None,  # thing 类的实例 ID 由 active_learning 阶段分配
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

    GeoJSON 规范要求 WGS84(EPSG:4326)。若 source_crs 非 4326，给出警告
    （调用方应先 reproject 到 4326 再写）。
    """
    os.makedirs(os.path.dirname(os.path.abspath(output_path)) or ".", exist_ok=True)

    if source_crs is not None and int(source_crs) != 4326:
        logger.warning(
            "GeoJSON 应使用 WGS84(EPSG:4326)，当前 crs=%s，"
            "建议先调用 preprocessor.reproject 转换", source_crs,
        )

    gdf = _to_geodataframe(features, crs=4326)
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
    crs: Optional[int] = 4326,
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
    crs: Optional[int] = 4326,
) -> str:
    """按原始图层名分组写入 GeoPackage 多图层 [STD-18]

    每个图层名 → 一个 GPKG layer（图层名经 sanitize 适配 OGR 命名规范）。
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
    for feat in features:
        by_layer.setdefault(feat.layer or "unknown", []).append(feat)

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
        return write_gpkg(features, output_path, layer_name=layer_name)
    if fmt in ("shapefile", "shp"):
        return _write_shapefile(features, output_path, crs=source_crs or 4326)

    raise OutputError(f"不支持的输出格式: {output_format}")


def _write_shapefile(
    features: List[GISFeature], output_path: str, crs: int = 4326,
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

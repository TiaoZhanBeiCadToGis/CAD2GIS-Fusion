# -*- coding: utf-8 -*-
"""
config.py — 配置加载模块

参照标准：[STD-12] 两张外部映射表驱动规则引擎
         [STD-26] UTF-8编码

加载优先级：default_config.yaml → 环境变量覆盖 → 命令行参数覆盖
"""

from __future__ import annotations

import csv
import copy
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

import yaml

from .semantic_normalization.registry import NormalizationRegistry
from .exceptions import ConfigError
from .models import EncodingMappingRow, LayerMappingRow

logger = logging.getLogger(__name__)

# 项目根目录（cad2gis的上一级）
PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"


def _find_config(filename: str, config_dir: Optional[str] = None) -> Path:
    """查找配置文件，优先使用指定目录，fallback到项目config/"""
    if config_dir:
        p = Path(config_dir) / filename
        if p.is_file():
            return p
    p = CONFIG_DIR / filename
    if p.is_file():
        return p
    raise ConfigError(f"配置文件未找到: {filename}", source_file=str(p))


def load_yaml(filename: str, config_dir: Optional[str] = None) -> Dict[str, Any]:
    """加载YAML配置文件 [STD-26]"""
    path = _find_config(filename, config_dir)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
            return data if isinstance(data, dict) else {}
    except Exception as ex:
        raise ConfigError(f"YAML加载失败: {path} → {ex}", source_file=str(path))


def load_json(filename: str, config_dir: Optional[str] = None) -> Dict[str, Any]:
    """加载JSON配置文件 [STD-26]"""
    path = _find_config(filename, config_dir)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception as ex:
        raise ConfigError(f"JSON加载失败: {path} → {ex}", source_file=str(path))


def _deep_merge(base: Mapping[str, Any], overlay: Mapping[str, Any]) -> Dict[str, Any]:
    """Recursively merge a drawing profile without discarding global rules."""
    merged: Dict[str, Any] = dict(base)
    for key, value in overlay.items():
        current = merged.get(key)
        if isinstance(current, Mapping) and isinstance(value, Mapping):
            merged[key] = _deep_merge(current, value)
        else:
            merged[key] = value
    return merged


def load_layer_mapping(filename: str = "layer_mapping.csv",
                       config_dir: Optional[str] = None) -> List[LayerMappingRow]:
    """
    加载表1：要素重分类分层对照表 [STD-12]

    CSV格式：source_layer,geometry_type,target_code,mapping_type,priority,filter_condition,gis_layer_type,gis_field,category_type
    """
    path = _find_config(filename, config_dir)
    rows: List[LayerMappingRow] = []
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                rows.append(LayerMappingRow(
                    source_layer=row.get("source_layer", "").strip(),
                    geometry_type=row.get("geometry_type", "").strip(),
                    target_code=row.get("target_code", "").strip(),
                    mapping_type=row.get("mapping_type", "1:1").strip(),
                    priority=int(row.get("priority", "1").strip() or "1"),
                    filter_condition=row.get("filter_condition", "").strip(),
                    gis_layer_type=row.get("gis_layer_type", "").strip(),
                    gis_field=row.get("gis_field", "").strip(),
                    category_type=row.get("category_type", "stuff").strip(),
                ))
    except Exception as ex:
        raise ConfigError(f"layer_mapping.csv加载失败: {path} → {ex}", source_file=str(path))

    logger.info(f"加载要素重分类分层对照表: {len(rows)} 行")
    return rows


def load_encoding_mapping(filename: str = "encoding_mapping.csv",
                          config_dir: Optional[str] = None) -> List[EncodingMappingRow]:
    """
    加载表2：编码转换映射表 [STD-12]

    CSV格式：source_code,source_name,target_code,target_name,ext_code,xdata_index,xdata_appid
    """
    path = _find_config(filename, config_dir)
    rows: List[EncodingMappingRow] = []
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                rows.append(EncodingMappingRow(
                    source_code=row.get("source_code", "").strip(),
                    source_name=row.get("source_name", "").strip(),
                    target_code=row.get("target_code", "").strip(),
                    target_name=row.get("target_name", "").strip(),
                    ext_code=int(row.get("ext_code", "0").strip() or "0"),
                    xdata_index=row.get("xdata_index", "").strip(),
                    xdata_appid=row.get("xdata_appid", "").strip(),
                ))
    except Exception as ex:
        raise ConfigError(f"encoding_mapping.csv加载失败: {path} → {ex}", source_file=str(path))

    logger.info(f"加载编码转换映射表: {len(rows)} 行")
    return rows


class AppConfig:
    """
    全局应用配置

    加载优先级：default_config.yaml → 环境变量覆盖
    """

    def __init__(self, config_dir: Optional[str] = None):
        self._config_dir = config_dir
        self._raw: Dict[str, Any] = {}
        self.layer_mappings: List[LayerMappingRow] = []
        self.encoding_mappings: List[EncodingMappingRow] = []
        self.rules: Dict[str, Any] = {}
        self.semantic_normalization_registry: Optional[NormalizationRegistry] = None

    def load(self) -> "AppConfig":
        """加载全部配置"""
        self.__dict__.pop("_profile_base_raw", None)
        # 全局配置
        try:
            self._raw = load_yaml("default_config.yaml", self._config_dir)
        except ConfigError:
            logger.warning("default_config.yaml 未找到，使用默认值")
            self._raw = {}

        # 映射表
        try:
            self.layer_mappings = load_layer_mapping(config_dir=self._config_dir)
        except ConfigError:
            logger.warning("layer_mapping.csv 未找到，规则引擎将无法映射")

        try:
            self.encoding_mappings = load_encoding_mapping(config_dir=self._config_dir)
        except ConfigError:
            logger.warning("encoding_mapping.csv 未找到，CASS编码转换将不可用")

        # 规则集
        try:
            self.rules = load_json("default_rules.json", self._config_dir)
        except ConfigError:
            logger.warning("default_rules.json 未找到，使用空规则集")
            self.rules = {}

        # Unlike optional legacy files, a malformed semantic registry must fail
        # closed. Clear the previous object before reload so stale rules cannot
        # survive a rejected replacement.
        self.semantic_normalization_registry = None
        registry_name = self.get("semantic_normalization_registry", "semantic_normalization.json")
        try:
            if not isinstance(registry_name, str) or not registry_name.strip():
                raise ValueError("semantic_normalization_registry must be a filename")
            registry_path = _find_config(registry_name, self._config_dir)
            self.semantic_normalization_registry = NormalizationRegistry.load(registry_path)
        except (ConfigError, OSError, ValueError, TypeError) as ex:
            raise ConfigError(f"语义归一化 semantic registry 加载失败: {ex}") from ex

        return self

    def apply_semantic_profile(self, path: str | Path) -> "AppConfig":
        """Replace the requested profile; authorize its facts when reading CAD."""
        source = Path(path).expanduser().resolve()
        if not source.is_file():
            raise ConfigError(
                f"语义配置未找到: {source}", source_file=str(source)
            )
        try:
            with source.open("r", encoding="utf-8") as stream:
                overlay = yaml.safe_load(stream)
        except Exception as ex:
            raise ConfigError(
                f"语义配置加载失败: {source} → {ex}", source_file=str(source)
            ) from ex
        if not isinstance(overlay, dict):
            raise ConfigError(
                f"语义配置根节点必须是对象: {source}", source_file=str(source)
            )
        # Even legacy overlays are requests, never authority to import facts.
        # Replacing a request also revokes any previously resolved overlay.
        self._raw = self.profile_base()._raw
        self.__dict__.pop("_profile_base_raw", None)
        for key in ("semantic_profile_recipe", "semantic_profile_pending", "semantic_profile_source"):
            self._raw.pop(key, None)
        if overlay.get("kind") == "composition":
            self._raw["semantic_profile_recipe"] = overlay
        else:
            self._raw["semantic_profile_pending"] = overlay
        self._raw["semantic_profile_source"] = str(source)
        return self

    def profile_base(self) -> "AppConfig":
        """Clone the pre-resolution configuration for a new source.

        Only runtime switches and explicitly declared CRS values survive changes
        made to an effective config. Domain settings must be set on the base
        configuration, or supplied through a newly authorized profile.
        """
        effective = copy.deepcopy(self)
        baseline = effective.__dict__.pop("_profile_base_raw", None)
        if baseline is not None:
            runtime_keys = ("reviewed_drawing_autoload", "profile_family_autoload",
                            "review_workbench_enabled", "intermediate_dir", "output_format",
                            "llm_provider", "llm_model", "llm_api_key", "llm_base_url",
                            "llm_max_requests", "source_epsg_explicit", "target_epsg_explicit")
            for key in runtime_keys:
                if key in self._raw:
                    baseline[key] = copy.deepcopy(self._raw[key])
            for key in ("source_epsg", "target_epsg"):
                if self.get(key + "_explicit"):
                    baseline[key] = self.get(key)
            effective._raw = baseline
        return effective

    # ── 便捷属性 ──

    @property
    def source_epsg(self) -> Optional[int]:
        """声明的源坐标系 EPSG（null=不声明/沿用输入原坐标，透传不转换）"""
        v = self._raw.get("source_epsg")
        return int(v) if v else None

    @property
    def target_epsg(self) -> Optional[int]:
        v = self._raw.get("target_epsg")
        return int(v) if v else None

    @property
    def confidence_threshold(self) -> float:
        """低置信度阈值，低于此值触发LLM [STD-15]"""
        return float(self._raw.get("confidence_threshold", 0.6))

    @property
    def merge_tolerance(self) -> float:
        return float(self._raw.get("merge_tolerance", 0.01))

    @property
    def annotation_max_distance(self) -> float:
        return float(self._raw.get("annotation_max_distance", 5.0))

    @property
    def code_prefixes(self) -> List[str]:
        """CODE 实例编号前缀白名单(换数据时改 config 不改代码)。None/空→用默认。"""
        v = self._raw.get("code_prefixes")
        return list(v) if v else []

    @property
    def active_learning_batch_size(self) -> int:
        return int(self._raw.get("active_learning_batch_size", 50))

    @property
    def llm_model(self) -> str:
        if self._raw.get("llm_provider") == "api":
            return self._raw.get("llm_model", "")
        if self._raw.get("llm_provider") == "ollama":
            return self._raw.get("llm_model", "qwen3:1.7b")
        return os.environ.get(
            "OPENAI_MODEL",
            self._raw.get("llm_model", "gpt-3.5-turbo"),
        )

    @property
    def llm_base_url(self) -> str:
        if self._raw.get("llm_provider") == "api":
            return self._raw.get("llm_base_url", "")
        return os.environ.get(
            "OPENAI_BASE_URL",
            self._raw.get("llm_base_url", "https://api.openai.com/v1"),
        )

    @property
    def llm_api_key(self) -> str:
        if self._raw.get("llm_provider") == "api":
            return self._raw.get("llm_api_key", "")
        return os.environ.get(
            "OPENAI_API_KEY",
            self._raw.get("llm_api_key", ""),
        )

    @property
    def llm_cache_enabled(self) -> bool:
        """LLM 解析结果缓存开关(内存+磁盘)[移植队友签名缓存]"""
        return bool(self._raw.get("llm_cache_enabled", True))

    @property
    def llm_cache_path(self) -> str:
        """LLM 缓存磁盘文件路径(JSON,不入库)"""
        return self._raw.get("llm_cache_path", "config/llm_cache.json")

    @property
    def output_format(self) -> str:
        return self._raw.get("output_format", "geojson")

    @property
    def topology_tolerance(self) -> float:
        return float(self._raw.get("topology_tolerance", 0.01))

    @property
    def endpoint_link_tolerance(self) -> float:
        """线端点→设备点 CODE 匹配容差 + 6.6 端点重合检查容差（共用）

        两者共用保证自洽：link_endpoints 填的 ORIGINE/EXTREMITE 不会触发 6.6 误报
        （匹配距离 ≤ 重合检查容差）。赛方成品理想 0.001（端点精确重合），但 CAD
        输入绘制误差大（摩洛哥实测端点-设备中位距离 22 米），默认 1.0 米为合理
        工程容差；精确输入或配对数据可调回 0.001。源投影坐标系米。
        """
        return float(self._raw.get("endpoint_link_tolerance", 1.0))

    @property
    def device_search_radius(self) -> float:
        """线 buffer 搜索设备点半径（#62 线buffer搜索）

        沿整条线 buffer 搜索设备 CODE，非仅搜端点。解决 CAD 制图误差致设备点
        距缆线端点 20-30m 的填表率瓶颈。默认 25.0m，源投影坐标系米。
        独立于 endpoint_link_tolerance（后者用于 design_checker 6.6 严格检查）。
        """
        return float(self._raw.get("device_search_radius", 25.0))

    def get(self, key: str, default: Any = None) -> Any:
        """获取任意配置项"""
        return self._raw.get(key, default)


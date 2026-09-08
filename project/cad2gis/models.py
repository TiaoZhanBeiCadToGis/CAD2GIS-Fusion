# -*- coding: utf-8 -*-
"""
models.py — CAD2GIS 全局数据模型

本文件是项目"数据契约"，所有模块间通信必须使用此处定义的数据类。
修改任何数据类前，必须确认下游模块的兼容性。

参照标准：docs/development-standards.md
  [STD-01] Handle作为唯一标识
  [STD-02] 扩展码8类枚举
  [STD-03] geometry使用Shapely基本类型
  [STD-04] source_file全链路溯源
  [STD-14] 置信度框架 N₁∧N₂∧R⇒W
  [STD-18] 双层结构输出
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Dict, List, Optional, Tuple

from shapely.geometry import LineString, Point


# ──────────────────────────────────────────────────────────────
# ★ 扩展码枚举 [STD-02]
# 来源：毛硕论文表5.3：8类扩展码
# ──────────────────────────────────────────────────────────────

class ExtCode(IntEnum):
    """编码第7位：几何类型及特性标识"""
    NO_DETAIL = 0       # 无细化/占位
    SIMPLE_POINT = 1    # 简单点（基站、路灯、井盖）
    ORIENTED_POINT = 2  # 有向点（带方向的天线、箭头）
    SIMPLE_LINE = 3     # 简单无向线（普通光缆段、道路）
    ORIENTED_LINE = 4   # 有向线（有流向的管线、光缆方向）
    COMPLEX_LINE = 5    # 复合线实体（需细化处理的多段线）
    POLYGON = 7         # 面要素（机房、用地边界）
    ANNOTATION = 9      # 注记（文字标注）

    @classmethod
    def from_geometry_type(cls, geom_type: str, has_orientation: bool = False) -> "ExtCode":
        """根据几何类型和是否有方向角推断扩展码 [STD-02]"""
        if geom_type == "Point":
            return cls.ORIENTED_POINT if has_orientation else cls.SIMPLE_POINT
        elif geom_type == "LineString" or geom_type == "MultiLineString":
            return cls.ORIENTED_LINE if has_orientation else cls.SIMPLE_LINE
        elif geom_type == "Polygon" or geom_type == "MultiPolygon":
            return cls.POLYGON
        return cls.NO_DETAIL


# ──────────────────────────────────────────────────────────────
# 映射类型枚举 [STD-13]
# 来源：徐方斌论文第2.1.1节
# ──────────────────────────────────────────────────────────────

class MappingType(str):
    ONE_TO_ONE = "1:1"
    ONE_TO_MANY = "1:n"
    MANY_TO_ONE = "n:1"
    MANY_TO_MANY = "n:m"


# ──────────────────────────────────────────────────────────────
# category_type 枚举 [STD-27]
# 来源：FloorPlanCAD thing/stuff 双层分类
# ──────────────────────────────────────────────────────────────

class CategoryType:
    """要素分类：thing（可数实例）/ stuff（不可数语义）[STD-27]"""
    THING = "thing"   # 可数实例（基站、机房、光交箱）→ 需分配INSTANCE_ID
    STUFF = "stuff"   # 不可数语义（光缆段、管道）→ 仅语义标签


# ──────────────────────────────────────────────────────────────
# 层1 输出：原始CAD图元 [STD-01][STD-03][STD-04]
# ──────────────────────────────────────────────────────────────

@dataclass
class CADPrimitive:
    """从CAD文件解析出的原始图元，携带Handle和文件溯源"""

    handle: str                             # ★ 唯一标识 [STD-01]
    entity_type: str                        # LINE / POLYLINE / LWPOLYLINE / CIRCLE / ARC / POINT / INSERT / TEXT / MTEXT / HATCH
    layer: str                              # 原始图层名
    geometry: Any                           # Shapely几何对象 [STD-03]: Point | LineString | Polygon | MultiLineString | MultiPolygon
    is_closed: bool = False                 # 闭合多段线保守标记 [STD-07]
    text_content: Optional[str] = None      # TEXT/MTEXT的文字内容
    block_name: Optional[str] = None        # INSERT图块名，用于类型映射 [STD-06]
    orientation: Optional[float] = None     # 方向角 [STD-08]: 正北0°，顺时针，[0,360)
    xdata: Dict[str, Any] = field(default_factory=dict)       # ★ XData完整保留 [STD-09]
    block_attrs: Dict[str, Any] = field(default_factory=dict)  # ★ 图块增强属性 [STD-06]
    instance_code: Optional[str] = None    # ★ FTTH 实例编号(如 JAD-MAR-BAT-0001),INSERT 块属性/TEXT 提取,供前缀匹配+instance_id
    source_file: str = ""                   # ★ 源文件路径 [STD-04]
    color: Optional[int] = None             # CAD颜色索引
    linetype: Optional[str] = None          # CAD线型名
    attributes: Dict[str, Any] = field(default_factory=dict)   # 其他原始属性
    # ★ 方向角连续化表示（GAT-CADNet cos2α+sin2α思想）[STD-28]
    orientation_cos2: Optional[float] = None  # cos(2 * orientation_rad)
    orientation_sin2: Optional[float] = None  # sin(2 * orientation_rad)
    # ★ 8维摘要向量（SymPoint一图元一点思想）[STD-29]
    summary_vector: Optional[List[float]] = None  # [cx, cy, angle, length, type_onehot_4]

    @property
    def geometry_type_name(self) -> str:
        """返回几何类型的简短名称（用于映射表匹配）"""
        if self.geometry is None or self.geometry.is_empty:
            return "Unknown"
        return self.geometry.geom_type


# ──────────────────────────────────────────────────────────────
# 预检报告项
# ──────────────────────────────────────────────────────────────

@dataclass
class PrecheckItem:
    """源数据质量预检的单个问题项 [STD-16]"""
    handle: str
    layer: str
    issue_type: str             # not_closed / self_intersecting / empty / duplicate / dangling
    possible_causes: List[str] = field(default_factory=list)
    recommended_action: str = ""
    auto_fixable: bool = True


# ──────────────────────────────────────────────────────────────

@dataclass
class PrecheckReport:
    """源数据质量预检报告 [STD-16]"""
    source_file: str
    total_entities: int = 0
    issues: List[PrecheckItem] = field(default_factory=list)
    legend_filtered: int = 0  # 被图例过滤器移除的图元数
    table_filtered: int = 0   # 被通用表格网格识别器标记为版面元素的图元数
    profile_layout_marked: int = 0  # profile-specific detail/layout evidence
    spatial_zone: Dict[str, Any] = field(default_factory=dict)  # [STD-32] 区域自动检测报告
    timings_seconds: Dict[str, float] = field(default_factory=dict)

    @property
    def issue_count(self) -> int:
        return len(self.issues)

    @property
    def auto_fixable_count(self) -> int:
        return sum(1 for i in self.issues if i.auto_fixable)

    def by_type(self) -> Dict[str, List[PrecheckItem]]:
        """按问题类型分组"""
        result: Dict[str, List[PrecheckItem]] = {}
        for item in self.issues:
            result.setdefault(item.issue_type, []).append(item)
        return result


# ──────────────────────────────────────────────────────────────
# 层3 映射表行模型
# ──────────────────────────────────────────────────────────────

@dataclass
class LayerMappingRow:
    """表1：要素重分类分层对照表的一行 [STD-12]"""
    source_layer: str
    geometry_type: str          # Point / LineString / Polygon
    target_code: str
    mapping_type: str = "1:1"   # [STD-13]
    priority: int = 1
    filter_condition: str = ""  # 如 "area>50"
    gis_layer_type: str = ""    # PT / LN / PL / AN
    gis_field: str = ""
    category_type: str = "stuff"  # thing / stuff [STD-27]


@dataclass
class EncodingMappingRow:
    """表2：编码转换映射表的一行 [STD-12]"""
    source_code: str
    source_name: str
    target_code: str
    target_name: str
    ext_code: int = 0           # [STD-02]
    xdata_index: str = ""       # 数字或空
    xdata_appid: str = ""       # 如 "south"


# ──────────────────────────────────────────────────────────────
# 层3a/3b 输出：语义映射结果 [STD-14]
# ──────────────────────────────────────────────────────────────

@dataclass
class Evidence:
    """单条决策证据(可追溯"为什么判成这类")[移植队友 contracts.Evidence]

    kind: 决策来源类型
      exact_layer / code_prefix / layer_keyword / xdata / text / geometry
      llm_inference / ignored_layout / subtype_inference
    value: 命中的值(图层名/前缀/关键词/子类型等)
    rule_id: 触发的规则标识(映射行 source_layer / prefix / pattern 等)
    source_handles: 源图元 handle 元组
    """
    kind: str
    value: Any = None
    rule_id: Optional[str] = None
    source_handles: tuple = ()


@dataclass
class RuleMatch:
    """规则匹配结果（传递给置信度框架的输入）"""
    matched: bool = False
    match_type: str = ""        # exact_layer / block_keyword / geometry_pattern / text_pattern / xdata_pattern / none
    target_code: str = ""
    target_name: str = ""
    ext_code: int = 0
    mapping_type: str = "1:1"
    layer_mapping_row: Optional[LayerMappingRow] = None
    encoding_mapping_row: Optional[EncodingMappingRow] = None


@dataclass
class SemanticResult:
    """语义映射结果 [STD-01][STD-14]"""
    handle: str                             # ★ 唯一标识 [STD-01]
    feature_type: str                       # 标准类型名称
    standard_code: str                      # 标准编码（含第7位扩展码）
    confidence_geo: float = 0.0             # ★ N₁：几何置信度（直接观测）
    confidence_sem: float = 0.0             # ★ N₂：语义置信度（上下文隐含）
    confidence: float = 0.0                 # 综合置信度
    attributes: Dict[str, Any] = field(default_factory=dict)
    source: str = "RULE"                    # RULE / LLM / CROSS_LAYER / REVIEW
    mapping_type: str = "1:1"              # ★ [STD-13]
    ext_code: int = 0                       # [STD-02]
    review_required: bool = False           # 置信度<0.6时为True
    llm_hint: Optional[str] = None          # LLM的解释性说明
    category_type: str = "stuff"            # thing / stuff [STD-27]
    conflict_hint: Optional[str] = None     # BFR冲突消解记录 [STD-30]
    evidence: List["Evidence"] = field(default_factory=list)  # 决策证据链(仅报告用,不进GIS输出)


# ──────────────────────────────────────────────────────────────
# ★ 层3c 输出：最终语义结果（含冲突标记）[STD-30]
# 来源：VecFormer BFR分支融合思想
# ──────────────────────────────────────────────────────────────

@dataclass
class FinalSemanticResult(SemanticResult):
    """三引擎融合后的最终语义结果，含BFR冲突消解标记 [STD-30]"""

    @classmethod
    def from_semantic(cls, result: SemanticResult) -> "FinalSemanticResult":
        """从 SemanticResult 构建 FinalSemanticResult"""
        return cls(
            handle=result.handle,
            feature_type=result.feature_type,
            standard_code=result.standard_code,
            confidence_geo=result.confidence_geo,
            confidence_sem=result.confidence_sem,
            confidence=result.confidence,
            attributes=result.attributes,
            source=result.source,
            mapping_type=result.mapping_type,
            ext_code=result.ext_code,
            review_required=result.review_required,
            llm_hint=result.llm_hint,
            category_type=result.category_type,
            conflict_hint=result.conflict_hint,
            evidence=list(result.evidence),
        )


# ──────────────────────────────────────────────────────────────
# 层2.5 图例感知输出 [STD-31]
# 来源：图框图例过滤与视觉指纹方案 + AICV 线基表示思想
# ──────────────────────────────────────────────────────────────

@dataclass
class LegendRegion:
    """一个自动识别出的图例区（替代硬编码 bbox）"""
    xmin: float
    ymin: float
    xmax: float
    ymax: float
    symbol_count: int = 0          # 区内符号数
    layer_diversity: int = 0       # 区内不同业务图层数
    anchor_text: str = ""          # 触发锚点（如 "LEGENDS"），无则空


@dataclass
class LegendEntry:
    """图例字典单条：某图层符号 ↔ 设计师 TEXT 标注"""
    layer: str
    entity_type: str
    near_text: str                 # 相邻 TEXT 标注（设计师意图）
    color: Optional[int] = None    # 有效颜色（含 ByLayer 回退）
    linetype: Optional[str] = None # 有效线型（含 ByLayer 回退）
    geometry_type: str = ""        # Point / LineString / Polygon
    handle: str = ""
    target_layer: str = ""         # explicit eight-layer interpretation
    subtype: str = ""              # drawing-local legend subtype
    mapping_confidence: float = 0.0
    technical_attributes: Dict[str, Any] = field(default_factory=dict)
    mapping_rule: str = ""


@dataclass
class LegendDictionary:
    """图例感知产出：图例区 + 图层↔TEXT 映射 + 视觉特征

    供：
      - 层3a 规则引擎 legend_local 回退（未知图层兜底）
      - 层3b LLM 少样本（designer_labels 作为设计师意图证据）
      - 层2 图例过滤（非硬编码 bbox）
    """
    regions: List["LegendRegion"] = field(default_factory=list)
    entries: List["LegendEntry"] = field(default_factory=list)

    @property
    def layer_hints(self) -> Dict[str, str]:
        """图层名 → 设计师 TEXT 标注（去重，供 LLM 少样本）"""
        hints: Dict[str, str] = {}
        for e in self.entries:
            if e.near_text and e.layer:
                hints.setdefault(e.layer, e.near_text)
        return hints

    @property
    def designer_labels(self) -> List[Dict[str, Any]]:
        """设计师标签列表（entry 级，供 LLM 少样本渲染）"""
        return [
            {
                "layer": e.layer,
                "text": e.near_text,
                "color": e.color,
                "linetype": e.linetype,
                "geometry": e.geometry_type,
                "target_layer": e.target_layer,
                "subtype": e.subtype,
                "mapping_confidence": e.mapping_confidence,
                "technical_attributes": dict(e.technical_attributes),
                "mapping_rule": e.mapping_rule,
            }
            for e in self.entries
            if e.near_text
        ]


# ──────────────────────────────────────────────────────────────
# 层5 输出：GIS要素（双层结构）[STD-18]
# ──────────────────────────────────────────────────────────────

@dataclass
class GISFeature:
    """GIS输出要素 [STD-01][STD-04][STD-10][STD-18]"""
    handle: str                             # ★ [STD-01]
    feature_type: str
    standard_code: str
    ext_code: int = 0                       # [STD-02]
    geometry: Any = None                    # Shapely几何 [STD-03]
    layer: str = ""                         # 原始图层
    source_file: str = ""                   # ★ [STD-04]
    confidence: float = 0.0
    orientation: Optional[float] = None     # ★ [STD-08]
    category_type: str = "stuff"            # thing / stuff [STD-27]
    instance_id: Optional[str] = None       # thing类要素的唯一实例ID [STD-27]
    source_crs: Optional[int] = None        # 声明的源坐标系EPSG（null=沿用输入原坐标）[STD-16]

    # 固定字段
    fixed_props: Dict[str, Any] = field(default_factory=dict)

    # ★ JSON兜底字段 [STD-10]
    cad_xdata_json: str = "{}"
    block_attrs_json: str = "{}"
    text_labels_json: str = "[]"

    def to_geojson_properties(self) -> Dict[str, Any]:
        """导出为GeoJSON properties字典 [STD-18]"""
        props = {
            "FEATURE_TYPE": self.feature_type,
            "STANDARD_CODE": self.standard_code,
            "EXT_CODE": self.ext_code,
            "LAYER": self.layer,
            "HANDLE": self.handle,
            "SOURCE_FILE": self.source_file,
            "CONFIDENCE": round(self.confidence, 4),
            "ORIENTATION": self.orientation,
            "CATEGORY_TYPE": self.category_type,
            "INSTANCE_ID": self.instance_id,
            "SOURCE_CRS": self.source_crs,
        }
        props.update(self.fixed_props)
        props["CAD_XDATA"] = self.cad_xdata_json
        props["BLOCK_ATTRS"] = self.block_attrs_json
        props["TEXT_LABELS"] = self.text_labels_json
        return props


# ──────────────────────────────────────────────────────────────
# ★ 三维度八分类误差分析 [STD-22]
# 来源：毛硕论文5.5.2节
# ──────────────────────────────────────────────────────────────

@dataclass
class ErrorAnalysis:
    """三维度八分类误差分析 [STD-22]"""

    # 维度1：完整性
    integrity: Dict[str, int] = field(default_factory=lambda: {
        "missing_layer": 0,
        "missing_feature": 0,
        "missing_attribute": 0,
    })
    # 维度2：准确性
    accuracy: Dict[str, int] = field(default_factory=lambda: {
        "position_error": 0,
        "geometry_type_error": 0,
        "semantic_error": 0,
        "attribute_value_error": 0,
    })
    # 维度3：一致性
    consistency: Dict[str, int] = field(default_factory=lambda: {
        "topology_error": 0,
    })

    @property
    def total_errors(self) -> int:
        return sum(self.integrity.values()) + sum(self.accuracy.values()) + sum(self.consistency.values())

    def to_dict(self) -> Dict[str, Any]:
        return {
            "integrity": dict(self.integrity),
            "accuracy": dict(self.accuracy),
            "consistency": dict(self.consistency),
            "total_errors": self.total_errors,
        }


# ──────────────────────────────────────────────────────────────
# 层6 输出：设计合理性检查报告 [STD-19]
# ──────────────────────────────────────────────────────────────

@dataclass
class DesignHealthReport:
    """设计合理性检查报告 [STD-19]"""
    total_entities: int = 0
    mapped_entities: int = 0
    unmapped_entities: List[Dict[str, Any]] = field(default_factory=list)
    missing_types: List[str] = field(default_factory=list)
    topology_issues: List[Dict[str, Any]] = field(default_factory=list)
    hole_polygons_handled: int = 0
    precheck_comparison: Dict[str, Any] = field(default_factory=dict)
    error_analysis: ErrorAnalysis = field(default_factory=ErrorAnalysis)
    geometry_relation_issues: List[Dict[str, Any]] = field(default_factory=list)  # 平行/正交/共端点异常 [STD-31]
    score: float = 0.0
    score_breakdown: Dict[str, Any] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    suggestions: List[str] = field(default_factory=list)

    @property
    def mapping_rate(self) -> float:
        if self.total_entities == 0:
            return 0.0
        return self.mapped_entities / self.total_entities


# ──────────────────────────────────────────────────────────────
# ★ 网络拓扑节点/边 [STD-20]
# 来源：刘江涛论文第2.1.2-2.1.3节
# ──────────────────────────────────────────────────────────────

@dataclass
class NetworkNode:
    """拓扑节点"""
    id: str
    geometry: Point
    connected_edges: List[str] = field(default_factory=list)


@dataclass
class NetworkEdge:
    """拓扑边（管线/光缆段）"""
    id: str
    geometry: LineString
    us_node_id: str            # 上游节点ID
    ds_node_id: str            # 下游节点ID
    attributes: Dict[str, Any] = field(default_factory=dict)


# ──────────────────────────────────────────────────────────────
# 置信度计算框架 [STD-14]
# 来源：欧立业论文 N₁∧N₂∧R⇒W
# ──────────────────────────────────────────────────────────────

class ConfidenceFramework:
    """
    置信度计算框架 [STD-14]

    N₁：源类可直接观测的属性（图层名、几何类型、颜色、线型）
    N₂：由源类语义上下文推出的属性（XData含义、周围实体关系、文字标注语义）
    R ：分类规则（映射表规则、几何判定逻辑、LLM推理）
    W ：映射关系（SemanticResult）

    公式：Confidence = (N₁ × 0.5 + N₂ × 0.3) × R
    """

    @staticmethod
    def compute_n1(prim: CADPrimitive) -> float:
        """计算直接观测属性置信度 [STD-14]"""
        score = 0.0
        if prim.layer and prim.layer != "0":
            score += 0.3
        if prim.geometry is not None and not prim.geometry.is_empty:
            score += 0.25
        if prim.entity_type in ("LINE", "POLYLINE", "LWPOLYLINE",
                                "HATCH", "REGION", "INSERT", "POINT"):
            score += 0.2
        if prim.color is not None and prim.color != 0:
            score += 0.1
        if prim.linetype is not None and prim.linetype not in ("", "ByLayer", "Continuous"):
            score += 0.15
        return min(score, 1.0)

    @staticmethod
    def compute_n2(prim: CADPrimitive) -> float:
        """计算上下文隐含属性置信度 [STD-14]"""
        score = 0.0
        if prim.xdata and len(prim.xdata) > 0:
            score += 0.4
        if prim.text_content:
            score += 0.3
        if prim.block_attrs and len(prim.block_attrs) > 0:
            score += 0.2
        if prim.attributes.get("_has_neighbors"):
            score += 0.1
        return min(score, 1.0)

    @staticmethod
    def compute_r(rule_match: Optional[RuleMatch] = None) -> float:
        """计算规则匹配度 [STD-14]"""
        if rule_match is None or not rule_match.matched:
            return 0.0
        mt = rule_match.match_type
        if mt == "exact_layer":
            return 0.95
        elif mt == "code_prefix":
            return 0.85
        elif mt == "layer_keyword":
            return 0.80
        elif mt == "geometry_pattern":
            return 0.70
        elif mt == "text_pattern":
            return 0.65
        elif mt == "block_keyword":
            return 0.85
        elif mt == "xdata_pattern":
            return 0.80
        elif mt == "legend_local":
            return 0.50  # 图例字典回退 [STD-31]：设计师标注作先验，低置信须 review
        return 0.40

    @classmethod
    def compute(cls, prim: CADPrimitive,
                rule_match: Optional[RuleMatch] = None) -> Tuple[float, float, float]:
        """
        综合计算置信度 [STD-14]

        Returns:
            (n1, n2, final_confidence)
        """
        n1 = cls.compute_n1(prim)
        n2 = cls.compute_n2(prim)
        r = cls.compute_r(rule_match)

        if n1 + n2 < 0.3:
            return n1, n2, 0.0

        final_conf = (n1 * 0.5 + n2 * 0.3) * r
        return n1, n2, min(final_conf, 1.0)

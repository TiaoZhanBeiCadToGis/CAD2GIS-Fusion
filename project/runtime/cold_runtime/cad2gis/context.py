# -*- coding: utf-8 -*-
"""
context.py — 流水线上下文

跨模块状态传递的容器，解决"层1的结果如何传到层6"的问题。
pipeline.py 在每层之间更新context，各模块从context读取上游结果。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .exceptions import CAD2GISError
from .models import (
    CADPrimitive,
    DesignHealthReport,
    GISFeature,
    LegendDictionary,
    NetworkEdge,
    NetworkNode,
    PrecheckReport,
    SemanticResult,
)

logger = logging.getLogger(__name__)


class PipelineCancelled(CAD2GISError):
    """Explicit cooperative cancellation, distinct from a broken UI callback."""


@dataclass
class PipelineContext:
    """
    流水线上下文

    生命周期：pipeline.run() 创建 → 各层读取/写入 → 最终输出

    设计原则：
    - 每层只写入自己的输出字段
    - 每层只读取上游的输出字段
    - 不允许跳层写入
    """

    # ── 输入 ──
    input_path: str = ""                    # 输入DXF/DWG文件路径
    input_files: List[str] = field(default_factory=list)  # 批量输入时所有文件

    # ── 层1 输出：input_parser ──
    primitives: List[CADPrimitive] = field(default_factory=list)
    annotations: List[CADPrimitive] = field(default_factory=list)  # TEXT/MTEXT单独存放

    # ── 层2 输出：preprocessor ──
    precheck_report: Optional[PrecheckReport] = None
    cleaned_primitives: List[CADPrimitive] = field(default_factory=list)

    # ── 层3 输出：semantic_mapper ──
    semantic_results: List[SemanticResult] = field(default_factory=list)

    # ── 层2.5 输出：图例感知 [STD-31] ──
    legend_dictionary: Optional["LegendDictionary"] = None

    # ── 层5 输出：output_writer ──
    gis_features: List[GISFeature] = field(default_factory=list)
    # 非业务但必须保留的语义证据：原始 TEXT/MTEXT 与表格/版面几何。
    auxiliary_features: List[GISFeature] = field(default_factory=list)
    # 只能进入人工复核、不得混入正式八层成果的候选对象。
    review_features: List[GISFeature] = field(default_factory=list)

    # ── 层6 输出 ──
    network_nodes: List[NetworkNode] = field(default_factory=list)
    network_edges: List[NetworkEdge] = field(default_factory=list)
    health_report: Optional[DesignHealthReport] = None

    # ── 配置 ──
    source_epsg: Optional[int] = None    # 声明的源 CRS（null=不声明/沿用输入原坐标，透传）
    target_epsg: Optional[int] = None    # 目标 CRS（null=不转换；显式指定则 reproject）
    output_path: str = ""
    output_format: str = "geojson"

    # ── 统计 ──
    stats: Dict[str, Any] = field(default_factory=dict)

    # ── 进度回调 [STD-25] ──
    on_progress: Optional[Any] = None       # Callable[[str], None]

    def report_progress(self, message: str) -> None:
        """上报进度 [STD-25]"""
        if self.on_progress:
            try:
                self.on_progress(message)
            except PipelineCancelled:
                raise
            except Exception:
                pass
        logger.info(message)

    def summary(self) -> Dict[str, Any]:
        """返回流水线执行摘要"""
        return {
            "input_path": self.input_path,
            "total_primitives": len(self.primitives),
            "total_annotations": len(self.annotations),
            "total_cleaned": len(self.cleaned_primitives),
            "total_semantic_results": len(self.semantic_results),
            "total_gis_features": len(self.gis_features),
            "total_review_features": len(self.review_features),
            "total_network_nodes": len(self.network_nodes),
            "total_network_edges": len(self.network_edges),
            "stats": self.stats,
        }

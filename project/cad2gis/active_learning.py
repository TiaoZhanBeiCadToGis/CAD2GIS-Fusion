# -*- coding: utf-8 -*-
"""
active_learning.py — 主动学习闭环（产品化阶段）

低置信度样本筛选 + 人工确认回写映射表 + 规则库增量更新，形成
"映射 → 低置信筛选 → 人工确认 → 回写规则 → 下次映射更准"的闭环。

三步（NEXT-STEPS 任务10）：
  1. select_active_samples   低置信度/待复核样本筛选
  2. apply_human_feedback    人工确认 → 规则建议 + 反馈日志（JSONL）
  3. update_rules            反馈日志 → 规则库增量更新（去重）

参照标准：
  [STD-15] LLM 兜底 + 主动学习闭环
  [STD-30] BFR 冲突消解（低置信/冲突样本优先送审）

安全设计：update_rules 默认 apply=False（dry_run），仅返回建议；
apply=True 才写 layer_mapping.csv / default_rules.json（去重追加，不破坏既有规则）。
本模块为离线工具，不接入 pipeline.run() 主路径（pipeline 已统计 n_review）。
"""

from __future__ import annotations

import csv
import json
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from .models import SemanticResult

logger = logging.getLogger(__name__)


def _evidence_to_str(evidence) -> str:
    """把 SemanticResult.evidence 列表拼成可读字符串(kind:rule_id | ...)供报告渲染。"""
    if not evidence:
        return ""
    return " | ".join(
        f"{getattr(e, 'kind', '')}:{getattr(e, 'rule_id', '') or ''}"
        for e in evidence
    )


# ──────────────────────────────────────────────────────────────
# 步骤1：低置信度样本筛选
# ──────────────────────────────────────────────────────────────

def select_active_samples(
    results: List[SemanticResult],
    threshold: float = 0.6,
    primitives_by_handle: Optional[Dict[str, Any]] = None,
    limit: int = 0,
) -> List[Dict[str, Any]]:
    """筛选待复核样本 [STD-15][STD-30]

    条件(口径改动 #51):review_required=True。
    confidence 不再卡入选(N₂ 恒≈0 致数学封顶,见 docs/progress/CHANGELOG #51),
    降级为排序用——按置信度升序(最低的优先送审)。

    Args:
        results: SemanticResult 列表
        threshold: 保留用于排序对照(不再用于筛选)
        primitives_by_handle: 可选 {handle: CADPrimitive}，补 layer/geometry_type/text_content
        limit: 最多返回数（0=不限）

    Returns:
        待确认样本列表
    """
    samples: List[Dict[str, Any]] = []
    pbh = primitives_by_handle or {}
    for r in results:
        if not r.review_required:
            continue
        prim = pbh.get(r.handle)
        geom_type = layer = text_content = ""
        if prim is not None:
            g = getattr(prim, "geometry", None)
            if g is not None:
                geom_type = g.geom_type
            layer = getattr(prim, "layer", "") or ""
            text_content = getattr(prim, "text_content", "") or ""
        samples.append({
            "handle": r.handle,
            "layer": layer,
            "geometry_type": geom_type,
            "text_content": text_content,
            "feature_type": r.feature_type,
            "standard_code": r.standard_code,
            "confidence": round(r.confidence, 4),
            "source": r.source,
            "review_required": r.review_required,
            "llm_hint": r.llm_hint,
            "conflict_hint": r.conflict_hint,
            "evidence": _evidence_to_str(getattr(r, "evidence", [])),
            "auto_rate_candidates": list(
                (getattr(r, "attributes", {}) or {}).get(
                    "auto_rate_candidates", []
                )
            ),
        })
    samples.sort(key=lambda s: s["confidence"])
    if limit > 0:
        samples = samples[:limit]
    logger.info("主动学习筛选: %d/%d 样本待复核 (阈值 %.2f)",
                len(samples), len(results), threshold)
    return samples


# ──────────────────────────────────────────────────────────────
# 步骤2：人工确认 → 规则建议 + 反馈日志
# ──────────────────────────────────────────────────────────────

def _infer_category_type(geometry_type: str) -> str:
    """几何 → category_type（Point=thing，线/面=stuff）"""
    return "thing" if geometry_type == "Point" else "stuff"


def apply_human_feedback(
    sample: Dict[str, Any],
    correction: Dict[str, Any],
    feedback_log_path: Optional[str] = None,
) -> Dict[str, Any]:
    """人工确认 → 生成规则建议，追加到反馈日志 [STD-15]

    Args:
        sample: select_active_samples 返回的样本项
        correction: {correct_standard_code, correct_feature_type,
                     correct_ext_code, rule_type: "layer"|"text"|"geometry"}
        feedback_log_path: 反馈日志路径（JSONL），None 不写日志

    Returns:
        规则建议 dict（含 rule_type + rule 字段）
    """
    rule_type = correction.get("rule_type", "layer")
    code = correction["correct_standard_code"]
    name = correction.get("correct_feature_type", "")
    ext = correction.get("correct_ext_code", 0)
    layer = sample.get("layer", "")
    geom = sample.get("geometry_type", "")
    text = sample.get("text_content", "")

    suggestion: Dict[str, Any] = {
        "rule_type": rule_type,
        "source_handle": sample.get("handle"),
        "from": {
            "layer": layer, "geometry_type": geom, "text_content": text,
            "old_standard_code": sample.get("standard_code"),
            "old_confidence": sample.get("confidence"),
        },
        "to": {
            "standard_code": code, "feature_type": name, "ext_code": ext,
        },
    }

    if rule_type == "layer":
        suggestion["rule"] = {
            "source_layer": layer, "geometry_type": geom,
            "target_code": code, "mapping_type": "1:1", "priority": 1,
            "filter_condition": "", "gis_layer_type": "",
            "gis_field": "YSDM", "category_type": _infer_category_type(geom),
        }
    elif rule_type == "text" and text:
        suggestion["rule"] = {
            "pattern": text, "target_code": code,
            "target_name": name, "ext_code": ext,
        }
    elif rule_type == "geometry":
        suggestion["rule"] = {
            "geometry_type": geom, "target_code": code,
            "target_name": name, "ext_code": ext,
        }
    else:
        suggestion["rule"] = None
        suggestion["note"] = f"rule_type={rule_type} 缺少必要输入(layer/text)，未生成规则"

    if feedback_log_path:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(feedback_log_path)) or ".",
                        exist_ok=True)
            with open(feedback_log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(suggestion, ensure_ascii=False) + "\n")
        except OSError as ex:
            logger.warning("反馈日志写入失败: %s", ex)

    return suggestion


# ──────────────────────────────────────────────────────────────
# 步骤3：规则库增量更新（去重）
# ──────────────────────────────────────────────────────────────

_LAYER_HEADER = ["source_layer", "geometry_type", "target_code", "mapping_type",
                 "priority", "filter_condition", "gis_layer_type", "gis_field",
                 "category_type"]


def _append_layer_rules(suggestions: List[Dict[str, Any]], path: str) -> int:
    """追加 layer 规则到 CSV（去重：source_layer+geometry_type 已存在则跳过）"""
    existing: set = set()
    try:
        with open(path, "r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                existing.add((row.get("source_layer", ""), row.get("geometry_type", "")))
    except FileNotFoundError:
        pass

    n = 0
    with open(path, "a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=_LAYER_HEADER)
        for s in suggestions:
            rule = s.get("rule")
            if not rule or s.get("rule_type") != "layer":
                continue
            key = (rule.get("source_layer", ""), rule.get("geometry_type", ""))
            if not key[0] or key in existing:
                continue
            writer.writerow(rule)
            existing.add(key)
            n += 1
    return n


def _append_json_rules(
    suggestions: List[Dict[str, Any]], path: str,
) -> Tuple[int, int]:
    """追加 text/geometry 规则到 default_rules.json（去重）"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        data = {}
    data.setdefault("text_patterns", [])
    data.setdefault("geometry_patterns", [])

    existing_text = {p.get("pattern") for p in data["text_patterns"]}
    existing_geom = {
        (p.get("geometry_type"), p.get("area_min"), p.get("area_max"), p.get("is_closed"))
        for p in data["geometry_patterns"]
    }

    nt = ng = 0
    for s in suggestions:
        rule = s.get("rule")
        if not rule:
            continue
        if s.get("rule_type") == "text":
            pat = rule.get("pattern")
            if pat and pat not in existing_text:
                data["text_patterns"].append(rule)
                existing_text.add(pat)
                nt += 1
        elif s.get("rule_type") == "geometry":
            key = (rule.get("geometry_type"), rule.get("area_min"),
                   rule.get("area_max"), rule.get("is_closed"))
            if rule.get("geometry_type") and key not in existing_geom:
                data["geometry_patterns"].append(rule)
                existing_geom.add(key)
                ng += 1

    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return nt, ng


def update_rules(
    feedback_log_path: str,
    layer_mapping_path: Optional[str] = None,
    rules_json_path: Optional[str] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """读反馈日志 → 聚合 → 增量更新规则库（去重）[STD-15]

    Args:
        feedback_log_path: 反馈日志（JSONL）
        layer_mapping_path: layer_mapping.csv（None 不更新）
        rules_json_path: default_rules.json（None 不更新）
        apply: False=dry_run 仅返回统计；True=写入文件

    Returns:
        {suggestions, applied:{layer,text,geometry}, skipped, apply}
    """
    suggestions: List[Dict[str, Any]] = []
    try:
        with open(feedback_log_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    suggestions.append(json.loads(line))
    except FileNotFoundError:
        logger.warning("反馈日志不存在: %s", feedback_log_path)
        return {"suggestions": [], "applied": {"layer": 0, "text": 0, "geometry": 0},
                "skipped": 0, "apply": apply}

    applied = {"layer": 0, "text": 0, "geometry": 0}
    skipped = 0

    if apply:
        if layer_mapping_path:
            applied["layer"] = _append_layer_rules(suggestions, layer_mapping_path)
        if rules_json_path:
            nt, ng = _append_json_rules(suggestions, rules_json_path)
            applied["text"] = nt
            applied["geometry"] = ng
    else:
        for s in suggestions:
            rule = s.get("rule")
            rt = s.get("rule_type")
            if not rule or rt not in applied:
                skipped += 1
            else:
                applied[rt] += 1

    logger.info("规则更新: %d 建议, apply=%s, 写入 %s",
                len(suggestions), apply, applied)
    return {"suggestions": suggestions, "applied": applied,
            "skipped": skipped, "apply": apply}


# ──────────────────────────────────────────────────────────────
# 主入口：闭环串联器
# ──────────────────────────────────────────────────────────────

class ActiveLearner:
    """主动学习闭环串联器

    持 threshold + 反馈日志路径，提供 select / feedback / update 三步。
    """

    def __init__(self, config=None, threshold: float = 0.6,
                 feedback_log: Optional[str] = None):
        if config is not None:
            t = getattr(config, "active_learning_threshold", None)
            if t is None and hasattr(config, "get"):
                t = config.get("active_learning_threshold", None)
            if t is not None:
                threshold = float(t)
        self.threshold = float(threshold)
        self.feedback_log = feedback_log or os.path.join(
            "config", "active_learning_feedback.jsonl")

    def select(self, results, primitives_by_handle=None, limit=0):
        return select_active_samples(
            results, self.threshold, primitives_by_handle, limit)

    def feedback(self, sample, correction):
        return apply_human_feedback(sample, correction, self.feedback_log)

    def update(self, layer_mapping_path=None, rules_json_path=None, apply=False):
        return update_rules(self.feedback_log, layer_mapping_path,
                            rules_json_path, apply)

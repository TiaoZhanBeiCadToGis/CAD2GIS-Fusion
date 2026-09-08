# -*- coding: utf-8 -*-
"""
auto_rate_metrics.py — 可审计自动转换率指标计算

计算语义映射的自动接受率与候选路由统计，供 pipeline 上下文推断与抽检报告使用。
指标设计遵循"可审计"原则：每个自动接受的样本都可追溯到具体匹配路由。

参照标准：[STD-14] 置信度框架（自动接受口径的指标侧）
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, Set

from .models import GISFeature, SemanticResult


def unclassified_codes(config) -> Set[str]:
    result = {""}
    for category in config.get("standard_categories") or []:
        if not isinstance(category, dict):
            continue
        name = str(category.get("name", ""))
        if name.startswith("未分类"):
            result.add(str(category.get("code", "")))
    return result


def compute_auto_rate_metrics(
    features: Iterable[GISFeature],
    semantic_results: Iterable[SemanticResult],
    config,
) -> Dict[str, Any]:
    # 辅助关系线不是八大业务要素，不应稀释业务自动率；它们有独立的
    # DATA_ROLE=RELATION 审计口径。
    features = [
        feature for feature in features
        if (feature.fixed_props or {}).get("DATA_ROLE") not in {
            "RELATION", "EVIDENCE"
        }
    ]
    semantics = {result.handle: result for result in semantic_results}
    placeholders = unclassified_codes(config)
    total = len(features)
    auto_accepted = 0
    effective_auto = 0
    unclassified = 0
    candidate_review = 0
    rule_direct = model_verified = source_review = derived = 0
    for feature in features:
        result = semantics.get(feature.handle)
        is_review = bool(result.review_required) if result else True
        if result is None:
            derived += 1
        elif is_review:
            source_review += 1
        elif feature.standard_code not in placeholders:
            if result.source == "MODEL_VERIFIED":
                model_verified += 1
            else:
                rule_direct += 1
        if not is_review:
            auto_accepted += 1
        if feature.standard_code in placeholders:
            unclassified += 1
        elif not is_review:
            effective_auto += 1
        if (
            is_review
            and result is not None
            and result.attributes.get("auto_rate_candidates")
        ):
            candidate_review += 1
    return {
        "automatic_acceptance_breakdown": {
            "denominator": total, "source_rule_accepted": rule_direct,
            "source_model_verified": model_verified, "source_review": source_review,
            "derived_without_direct_semantic": derived,
            "rule_direct_share": round(rule_direct / max(total, 1), 4),
            "scope": "final_business_features_direct_source_semantic_coverage",
            "note": "派生对象无直接源语义记录，独立审计；此覆盖率不是识别失败率或人工准确率。",
        },
        "auto_accepted": auto_accepted,
        "auto_conversion_rate": round(auto_accepted / max(total, 1), 4),
        "effective_auto_accepted": effective_auto,
        "effective_auto_rate": round(effective_auto / max(total, 1), 4),
        "unclassified_features": unclassified,
        "candidate_review_objects": candidate_review,
        "candidate_coverage_rate": round(candidate_review / max(total, 1), 4),
    }


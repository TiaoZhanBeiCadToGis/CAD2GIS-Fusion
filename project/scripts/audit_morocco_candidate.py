# -*- coding: utf-8 -*-
"""Generate machine and human audit artifacts for an isolated Morocco candidate."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List

import geopandas as gpd
import pyogrio


BUSINESS_LAYERS = ["SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO"]


def _clean(value: Any) -> Any:
    if value is None:
        return None
    try:
        if value != value:
            return None
    except Exception:
        pass
    if hasattr(value, "item"):
        value = value.item()
    return value if isinstance(value, (str, int, float, bool)) else str(value)


def _records(gpkg: Path, formal: bool) -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    for layer, _geometry_type in pyogrio.list_layers(gpkg):
        frame = gpd.read_file(gpkg, layer=layer)
        for row_index, row in frame.iterrows():
            props = {name: _clean(row[name]) for name in frame.columns if name != "geometry"}
            source_handle = str(props.get("SOURCE_HANDLE") or props.get("HANDLE") or f"{layer}-{row_index}")
            geometry = row.geometry
            status = "FORMAL_AUTO_ACCEPTED" if formal else "GIS_REVIEW_REQUIRED"
            category = "EVIDENCE_AUTO_FIXED" if formal else "NEEDS_GIS_REVIEW"
            missing = sorted(
                name for name, value in props.items()
                if value is None and name not in {"REF_NRO", "CODE_PTC", "CODE_INFRA"}
            )
            result.append({
                "audit_id": f"{layer}:{source_handle}",
                "delivery_scope": "FORMAL" if formal else "REVIEW",
                "layer": layer,
                "source_handle": source_handle,
                "source_layer": props.get("SOURCE_LAYER") or props.get("ORIGINAL_LAYER"),
                "original_id": props.get("ORIGINAL_ID"),
                "code": props.get("CODE"),
                "standard_code": props.get("STANDARD_CODE") or props.get("ORIGINAL_STANDARD_CODE"),
                "classification_evidence": props.get("CLASSIFICATION_SOURCE") or props.get("SEMANTIC_STATUS"),
                "geometry_wkt": geometry.wkt if geometry is not None and not geometry.is_empty else None,
                "original_geometry_wkt": props.get("ORIGINAL_GEOMETRY_WKT") or props.get("SOURCE_GEOMETRY_WKT"),
                "geometry_evidence": props.get("ACCESS_EVIDENCE") or props.get("TOPOLOGY_EVIDENCE") or props.get("ENCLOSURE_EVIDENCE"),
                "network": {
                    key: props.get(key) for key in (
                        "ORIGINE", "EXTREMITE", "REF_PM", "REF_SRO", "CABLE_AMONT",
                        "BPE_CODE", "CODE_INFRA", "CODE_PTC",
                    ) if props.get(key) is not None
                },
                "field_provenance": props.get("FIELD_PROVENANCE"),
                "review_status": props.get("REVIEW_STATUS") or status,
                "review_reason": props.get("REVIEW_REASON"),
                "issue_category": category,
                "reasonable_null_fields": missing,
                "properties": props,
            })
    return result


def _layer_counts(gpkg: Path) -> Dict[str, int]:
    return {layer: len(gpd.read_file(gpkg, layer=layer)) for layer, _ in pyogrio.list_layers(gpkg)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate-dir", required=True)
    parser.add_argument("--previous-gpkg")
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args()
    candidate = Path(args.candidate_dir).resolve()
    output = Path(args.out_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    gpkg = next((candidate / "gpkg").glob("*.gpkg"))
    review_gpkg = next((candidate / "review").glob("*.gpkg"))
    formal = _records(gpkg, True)
    review = _records(review_gpkg, False)
    report_path = next(candidate.glob("*_report.json"))
    report = json.loads(report_path.read_text(encoding="utf-8"))
    hard_error_count = sum(
        item.get("severity") == "ERROR" for item in report.get("findings", [])
    )
    previous_counts = _layer_counts(Path(args.previous_gpkg)) if args.previous_gpkg else {}
    current_counts = _layer_counts(gpkg)
    categories = Counter(item["issue_category"] for item in formal + review)
    payload = {
        "scope": "Morocco AGA-Al Baraka TR2 only",
        "candidate": str(candidate),
        "crs": "EPSG:4326",
        "policy_version": "AGA-MOROCCO-AUDIT-20260822-v2",
        "formal_counts": current_counts,
        "previous_counts": previous_counts,
        "category_counts": dict(categories),
        "health": report.get("health", {}),
        "hard_error_count": hard_error_count,
        "morocco_delivery": report.get("morocco_delivery", {}),
        "objects": formal + review,
    }
    json_path = output / "AGA_逐对象机器审计_20260822.json"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# 摩洛哥 AGA 候选逐对象审计（2026-08-22）", "",
        "> 仅适用于 AGA-Al Baraka TR2；候选隔离，不覆盖 final/Morocco。", "",
        "## 结论", "",
        f"- 正式八层：{sum(current_counts.values())} 个对象；CODE 完整 {sum(bool(item['code']) for item in formal)}/{len(formal)}。",
        f"- 复核数据：{len(review)} 条（包含对象候选、区域候选和拆分候选）。",
        f"- 硬错误：{hard_error_count}；管线评分 {report.get('health', {}).get('score')}。",
        f"- 属性完整度：{report.get('health', {}).get('attribute_completeness_score')}，按必填槽位真实计算。", "",
        "## 正式图层计数", "",
        "| 图层 | 上一候选 | 本候选 | 变化 |", "|---|---:|---:|---:|",
    ]
    for layer in BUSINESS_LAYERS:
        old, new = previous_counts.get(layer, 0), current_counts.get(layer, 0)
        lines.append(f"| {layer} | {old} | {new} | {new-old:+d} |")
    lines += [
        "", "## 关键纠正", "",
        "- IMB：文字插入点不再作为几何；只有唯一 CABLE 端点及有效服务 BOITE 引用的对象进入正式层。",
        "- CODE：BOITE 使用 PBO-/BPE- 类型前置词序；IMB 使用 AGA-ALB-TR2-BAT；原始 PB/BJ/Imm 保存在 ORIGINAL_ID。",
        "- CABLE：从唯一 SITE 根节点重新定向；不能证明方向或层级的线及其 INF 转复核。",
        "- INF：仅依据 AGA 已确认包裹关系派生；TYPE/MODE_POSE 无独立证据时为空，UNDERGROUND 为零。",
        "- 字段：REF_PM、端点、CABLE_AMONT、BPE_CODE 在 CODE 形成后回填并验证；本图无正式 PTECH，CODE_PTC/CODE_INFRA 按规则保持空值。", "",
        "## 仍需 GIS 复核", "",
    ]
    reasons = Counter(str(item.get("review_reason") or "候选对象需人工确认") for item in review)
    for reason, count in reasons.most_common():
        lines.append(f"- {reason}: {count}")
    lines += [
        "", "## 等待外部资料", "",
        "- ZNRO 与 REF_NRO：本图无权威 NRO 边界或编号，不生成。",
        "- PTECH、CODE_PTC 与 INF 端点：本图未形成可证明的正式 PTECH，不生成引用。",
        "- INF TYPE/MODE_POSE：包裹关系仅证明承载设施存在，不能证明 SOUTERRAIN/FACADE/AERIEN。",
        "- 厂家、产权、状态、详细地址等：无来源证据，保持 NULL。", "",
        "## 证据文件", "",
        "- docs/references/code_naming_golden_analysis.md",
        "- docs/references/摩洛哥四套Golden八图层字段填值分析_20260817.md",
        "- docs/references/golden_8layer_综合分析.md",
        "- docs/references/烽火八大图层字段字典.xlsx",
        "- docs/gis/morocco/source/qgis属性表字段获取与编写顺序表（完整版，以EJA02为例）_20260821.xlsx",
    ]
    (output / "AGA_逐对象人工审计_20260822.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"json": str(json_path), "markdown": str(output / 'AGA_逐对象人工审计_20260822.md'), "formal": len(formal), "review": len(review)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# -*- coding: utf-8 -*-
"""
sample_for_inspection.py — 抽检集生成器(正确率闭环的数据起点)

无配对真值下,正确率只能靠人工抽检估计。本脚本跑一次 pipeline,从
ctx.semantic_results 分两批抽样,导出待人工标注的 CSV:

  - 自动接受批: review_required=False(机器直接放行,可能分错没人拦)
  - 复核批:     review_required=True(已拦下待人看,复核后能否救对)

分层抽样:按 feature_type(8 标准层之一)分组,每层抽 N 条;自动接受批
多抽(是正确率估计主体),复核批少抽或全取。

CSV 留空列供数据组填写:
  IS_CORRECT        对=1 / 错=0 / 不确定=2
  CORRECT_TYPE      错了的话,正确 feature_type
  CORRECT_CODE      错了的话,正确 standard_code
  NOTE              根因备注(缺规则/缺CODE/几何兜底错/...)

用法(项目根):
  ../../cadTogis/.venv/Scripts/python.exe scripts/sample_for_inspection.py \\
      --input "data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg" \\
      --per-layer 15 --review-per-layer 10 \\
      --output data/output/inspection_sample.csv

跑完:数据组填 IS_CORRECT 等列 → 规则组按 IS_CORRECT=0 的行调
active_learning 闭环回写 → 重跑本脚本对比正确率。
"""
from __future__ import annotations

import argparse
import csv
import random
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cad2gis.config import AppConfig
from cad2gis.pipeline import Pipeline

# 抽样固定种子(可复现;换种子换一批样本)
DEFAULT_SEED = 20260723

# CSV 表头:机器填的列 + 留空待人工填的列
COLUMNS = [
    "BATCH",            # auto / review
    "HANDLE",
    "PARENT_HANDLE",    # _m 派生图元的父图元 handle，非派生为空
    "FEATURE_TYPE",     # 系统给的类型(8 标准层之一或未分类)
    "STANDARD_CODE",    # 系统给的编码
    "CONFIDENCE",
    "SOURCE",           # RULE / LLM / CROSS_LAYER / REVIEW
    "LAYER",            # 原始 CAD 图层名
    "GEOMETRY_TYPE",
    "GEOMETRY_WKT",     # 几何 WKT 字符串(handle 失效时按坐标定位)
    "TEXT_CONTENT",     # 标注文字(可能有 CODE 线索)
    "INSTANCE_CODE",
    "CONFLICT_HINT",
    "LLM_HINT",
    "EVIDENCE",
    # ── 以下人工填 ──
    "IS_CORRECT",       # 1=对 0=错 2=不确定
    "CORRECT_TYPE",     # 错了填正确 feature_type
    "CORRECT_CODE",     # 错了填正确 standard_code
    "NOTE",             # 根因备注
]


def _geom_type(prim) -> str:
    g = getattr(prim, "geometry", None)
    return g.geom_type if g is not None and not g.is_empty else ""


def _geom_wkt(prim) -> str:
    """返回几何的 WKT 字符串,供 GIS 组按坐标定位要素(handle 失效时兜底)。"""
    g = getattr(prim, "geometry", None)
    return g.wkt if g is not None and not g.is_empty else ""


def _evidence_str(result) -> str:
    ev = getattr(result, "evidence", None) or []
    return " | ".join(
        f"{getattr(e, 'kind', '')}:{getattr(e, 'rule_id', '') or ''}" for e in ev
    ) or ""


def build_primitives_by_handle(primitives: List[Any]) -> Dict[str, Any]:
    """handle → CADPrimitive,给样本补原始图层/几何/文字。"""
    return {p.handle: p for p in primitives if getattr(p, "handle", None)}


def _parent_handle(handle: str) -> Optional[str]:
    """提取 _m 派生图元的父 handle。如 10070747_m57 → 10070747；非派生返回 None。"""
    import re
    m = re.match(r"^(.+)_m\d+$", handle)
    return m.group(1) if m else None


def sample_by_feature_type(
    results: List[Any],
    primitives_by_handle: Dict[str, Any],
    cleaned_by_handle: Dict[str, Any],
    per_layer: int,
    want_review: bool,
    rng: random.Random,
) -> List[Dict[str, Any]]:
    """按 feature_type 分层抽样。

    Args:
        want_review: True=只取复核批(review_required=True),
                     False=只取自动接受批(review_required=False)
        cleaned_by_handle: ctx.cleaned_primitives 的 handle→prim 映射,
                          _m 派生图元在这里而非 ctx.primitives。

    排除 IGNORED_LAYOUT:版面噪音(outline/BOEDER/COMPASS 等),本就该忽略,
    非"分错",计入正确率分母会污染估计。
    """
    groups: Dict[str, List[Any]] = defaultdict(list)
    for r in results:
        if bool(r.review_required) != want_review:
            continue
        ftype = r.feature_type or "UNCLASSIFIED"
        if ftype == "IGNORED_LAYOUT":
            continue
        groups[ftype].append(r)

    out: List[Dict[str, Any]] = []
    for ftype, items in sorted(groups.items()):
        rng.shuffle(items)
        picked = items[:per_layer] if per_layer > 0 else items  # 0=全取
        for r in picked:
            parent = _parent_handle(r.handle)
            # 双层查找：先原始 primitives，再 cleaned（_m 派生图元只在 cleaned 里）
            prim = primitives_by_handle.get(r.handle) or cleaned_by_handle.get(r.handle)
            # _m 派生图元：用父图元补 texture/instance_code
            parent_prim = primitives_by_handle.get(parent) if parent else None

            out.append({
                "BATCH": "review" if want_review else "auto",
                "HANDLE": r.handle,
                "PARENT_HANDLE": parent or "",
                "FEATURE_TYPE": r.feature_type,
                "STANDARD_CODE": r.standard_code,
                "CONFIDENCE": round(r.confidence, 4),
                "SOURCE": r.source,
                "LAYER": getattr(prim, "layer", "") or "" if prim else "",
                "GEOMETRY_TYPE": _geom_type(prim) if prim else "",
                "GEOMETRY_WKT": _geom_wkt(prim) if prim else "",
                "TEXT_CONTENT": (
                    (getattr(prim, "text_content", "") or "")
                    or (getattr(parent_prim, "text_content", "") or "")
                ) if prim or parent_prim else "",
                "INSTANCE_CODE": (
                    (getattr(prim, "instance_code", "") or "")
                    or (getattr(parent_prim, "instance_code", "") or "")
                ) if prim or parent_prim else "",
                "CONFLICT_HINT": r.conflict_hint or "",
                "LLM_HINT": r.llm_hint or "",
                "EVIDENCE": _evidence_str(r),
                # 人工列留空
                "IS_CORRECT": "",
                "CORRECT_TYPE": "",
                "CORRECT_CODE": "",
                "NOTE": "",
            })
    return out


def write_csv(rows: List[Dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        # utf-8-sig:Excel 直接打开不乱码
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def main(argv: Optional[List[str]] = None) -> int:
    # Windows console utf-8 fix
    import io
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

    ap = argparse.ArgumentParser(description="抽检集生成器")
    ap.add_argument("--input", required=True, help="CAD 输入(DXF/DWG)")
    ap.add_argument("--output", default="data/output/inspection_sample.csv",
                    help="输出 CSV 路径")
    ap.add_argument("--per-layer", type=int, default=15,
                    help="自动接受批每标准层抽样数(0=全取,默认15)")
    ap.add_argument("--review-per-layer", type=int, default=10,
                    help="复核批每标准层抽样数(0=全取,默认10)")
    ap.add_argument("--enable-llm", action="store_true", help="启用 LLM(默认关)")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED, help="抽样随机种子")
    args = ap.parse_args(argv)

    rng = random.Random(args.seed)

    input_path = str(Path(args.input).resolve())
    if not Path(input_path).is_file():
        print(f"[ERR] 输入不存在: {input_path}", file=sys.stderr)
        return 2

    # 跑一次 pipeline 拿 ctx(不落 GIS 文件,只取语义结果)
    config = AppConfig().load()
    pipe = Pipeline(config, enable_llm=args.enable_llm)
    out_dir = ROOT / "data" / "output" / "_inspection_run"
    ctx = pipe.run(input_path, str(out_dir), output_format="gpkg")

    results = ctx.semantic_results
    pbh = build_primitives_by_handle(ctx.primitives)
    cbh = build_primitives_by_handle(ctx.cleaned_primitives)
    n_total = len(results)
    n_review = sum(1 for r in results if r.review_required)
    n_auto = n_total - n_review

    auto_rows = sample_by_feature_type(results, pbh, cbh, args.per_layer, False, rng)
    review_rows = sample_by_feature_type(results, pbh, cbh, args.review_per_layer, True, rng)
    rows = auto_rows + review_rows

    out_path = Path(args.output).resolve()
    write_csv(rows, out_path)

    # 控制台摘要(组会用得着)
    print(f"\n{'='*60}")
    print(f"抽检集生成完成: {out_path}")
    print(f"输入: {Path(input_path).name}")
    print(f"语义结果总数: {n_total} (auto {n_auto} / review {n_review})")
    print(f"抽样: auto {len(auto_rows)} + review {len(review_rows)} = {len(rows)} 条")
    print(f"种子: {args.seed} (换种子换一批)")
    print(f"{'='*60}")
    print("\n自动接受批分层数(抽到):")
    _print_layer_counts(auto_rows)
    print("\n复核批分层数(抽到):")
    _print_layer_counts(review_rows)
    print(f"\n下一步: 数据组填 IS_CORRECT(1对/0错/2不确定)+CORRECT_*+NOTE,")
    print(f"        算 抽检正确率 = IS_CORRECT==1 的数 / 已填非空数。")
    return 0


def _print_layer_counts(rows: List[Dict[str, Any]]) -> None:
    if not rows:
        print("  (无)")
        return
    counts = defaultdict(int)
    for r in rows:
        counts[r["FEATURE_TYPE"] or "UNCLASSIFIED"] += 1
    for ftype, n in sorted(counts.items()):
        print(f"  {ftype:<20} {n}")


if __name__ == "__main__":
    raise SystemExit(main())

"""
sample_for_inspection.py — 抽检集生成器(正确率闭环的数据起点)

无配对真值下,正确率只能靠人工抽检估计。本脚本跑一次 pipeline,从
ctx.semantic_results 分两批抽样,导出待人工标注的 CSV:

  - 自动接受批: review_required=False(机器直接放行,可能分错没人拦)
  - 复核批:     review_required=True(已拦下待人看,复核后能否救对)

分层抽样:按 feature_type(8 标准层之一)分组,每层抽 N 条;自动接受批
多抽(是正确率估计主体),复核批少抽或全取。

空间分区(新增):自动检测 Y 坐标中位数,将图纸分为上半部物理平面图和
下半部原理图,按 --physical-ratio 偏置抽样,避免过度集中在原理图区。

CSV 留空列供数据组填写:
  IS_CORRECT        对=1 / 错=0 / 不确定=2
  CORRECT_TYPE      错了的话,正确 feature_type
  CORRECT_CODE      错了的话,正确 standard_code
  NOTE              根因备注(缺规则/缺CODE/几何兜底错/...)

用法(项目根):
  # 默认:自动分区,80%物理+20%原理图
  ../../cadTogis/.venv/Scripts/python.exe scripts/sample_for_inspection.py \\
      --input "data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg" \\
      --per-layer 15 --review-per-layer 10 \\
      --output data/output/inspection_sample.csv

  # 全物理区(禁用原理图区抽样):
  ../../cadTogis/.venv/Scripts/python.exe scripts/sample_for_inspection.py \\
      --input ... --physical-ratio 1.0

  # 手动指定分界线:
  ../../cadTogis/.venv/Scripts/python.exe scripts/sample_for_inspection.py \\
      --input ... --y-split 3706200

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
from typing import Any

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


def build_primitives_by_handle(primitives: list[Any]) -> dict[str, Any]:
    """handle → CADPrimitive,给样本补原始图层/几何/文字。"""
    return {p.handle: p for p in primitives if getattr(p, "handle", None)}


def auto_detect_y_split(primitives: list[Any]) -> float:
    """自动检测物理平面图与原理图的 Y 分界线。

    策略：取所有图元 centroid Y 的中位数。上半部（高Y）=物理平面图，
    下半部（低Y）=原理图。离群点（3σ 外）不计入。

    Returns:
        Y 分界值。Y >= 此值视为物理区，Y < 此值视为原理图区。
    """
    ys = []
    for p in primitives:
        g = getattr(p, "geometry", None)
        if g is None or g.is_empty:
            continue
        ys.append(g.centroid.y)

    if not ys:
        return 0.0

    # 移除离群点（3σ 外，如指北针/图例等孤立元素）
    import statistics
    mean_y = statistics.mean(ys)
    std_y = statistics.stdev(ys) if len(ys) > 1 else 0.0
    ys_clean = [y for y in ys if abs(y - mean_y) <= 3 * std_y] if std_y > 0 else ys

    return statistics.median(ys_clean)


def _primitive_y(handle: str, primitives_by_handle: dict[str, Any],
                 cleaned_by_handle: dict[str, Any]) -> float | None:
    """获取某 handle 对应图元的 centroid Y，用于空间分区。"""
    prim = primitives_by_handle.get(handle) or cleaned_by_handle.get(handle)
    if prim is None:
        return None
    g = getattr(prim, "geometry", None)
    if g is None or g.is_empty:
        return None
    return g.centroid.y


def _parent_handle(handle: str) -> str | None:
    """提取 _m 派生图元的父 handle。如 10070747_m57 → 10070747；非派生返回 None。"""
    import re
    m = re.match(r"^(.+)_m\d+$", handle)
    return m.group(1) if m else None


def _is_physical(handle: str, primitives_by_handle: dict[str, Any],
                 cleaned_by_handle: dict[str, Any], y_split: float) -> bool:
    """判断某 handle 对应图元是否在物理平面图区域（Y >= y_split）。"""
    y = _primitive_y(handle, primitives_by_handle, cleaned_by_handle)
    if y is None:
        return True  # 无几何 → 默认归物理区（保守）
    return y >= y_split


def sample_by_feature_type(
    results: list[Any],
    primitives_by_handle: dict[str, Any],
    cleaned_by_handle: dict[str, Any],
    per_layer: int,
    want_review: bool,
    rng: random.Random,
    y_split: float = 0.0,
    physical_ratio: float = 1.0,
) -> list[dict[str, Any]]:
    """按 feature_type 分层抽样，支持空间分区偏置。

    Args:
        want_review: True=只取复核批(review_required=True),
                     False=只取自动接受批(review_required=False)
        cleaned_by_handle: ctx.cleaned_primitives 的 handle→prim 映射,
                          _m 派生图元在这里而非 ctx.primitives。
        y_split: Y 分界线。Y>=此值=物理平面图区，Y<此值=原理图区。0=不分区。
        physical_ratio: 物理区抽检占比(0.0~1.0)。1.0=不分区(全从物理区+原理区混抽)。

    排除 IGNORED_LAYOUT:版面噪音(outline/BOEDER/COMPASS 等),本就该忽略,
    非"分错",计入正确率分母会污染估计。
    """
    groups: dict[str, list[Any]] = defaultdict(list)
    for r in results:
        if bool(r.review_required) != want_review:
            continue
        ftype = r.feature_type or "UNCLASSIFIED"
        if ftype == "IGNORED_LAYOUT":
            continue
        groups[ftype].append(r)

    # 是否启用空间分区
    use_spatial = y_split > 0 and physical_ratio < 1.0

    out: list[dict[str, Any]] = []
    for ftype, items in sorted(groups.items()):
        rng.shuffle(items)

        if use_spatial and per_layer > 0:
            # 按空间分区拆分
            physical_items = [r for r in items
                            if _is_physical(r.handle, primitives_by_handle, cleaned_by_handle, y_split)]
            schematic_items = [r for r in items
                             if not _is_physical(r.handle, primitives_by_handle, cleaned_by_handle, y_split)]

            n_physical = max(1, round(per_layer * physical_ratio))
            n_schematic = max(1, per_layer - n_physical)

            # 不足时从另一区补足
            if len(physical_items) < n_physical:
                shortage = n_physical - len(physical_items)
                n_schematic = min(len(schematic_items), n_schematic + shortage)
            if len(schematic_items) < n_schematic:
                shortage = n_schematic - len(schematic_items)
                n_physical = min(len(physical_items), n_physical + shortage)

            picked = physical_items[:n_physical] + schematic_items[:n_schematic]
        else:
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


def write_csv(rows: list[dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        # utf-8-sig:Excel 直接打开不乱码
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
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
    ap.add_argument("--y-split", type=float, default=0.0,
                    help="物理平面图/原理图 Y 分界线(默认自动检测)")
    ap.add_argument("--physical-ratio", type=float, default=0.8,
                    help="物理区抽检占比(0.0~1.0, 默认0.8). 仅在启用空间分区时生效")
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

    # 空间分区：自动检测 Y 分界线（用户可 --y-split 覆盖）
    y_split = args.y_split
    if y_split <= 0:
        y_split = auto_detect_y_split(ctx.primitives)
        print(f"[空间分区] 自动检测 Y 分界: {y_split:.0f}")
        n_physical = sum(1 for p in ctx.primitives
                        if getattr(p, 'geometry', None) and not p.geometry.is_empty
                        and p.geometry.centroid.y >= y_split)
        n_schematic = sum(1 for p in ctx.primitives
                         if getattr(p, 'geometry', None) and not p.geometry.is_empty
                         and p.geometry.centroid.y < y_split)
        print(f"  物理平面区(Y>={y_split:.0f}): {n_physical} 图元")
        print(f"  原理图区  (Y<{y_split:.0f}): {n_schematic} 图元")
    else:
        print(f"[空间分区] 使用指定 Y 分界: {y_split:.0f}")
    print(f"  物理区抽检占比: {args.physical_ratio:.0%}")

    auto_rows = sample_by_feature_type(
        results, pbh, cbh, args.per_layer, False, rng,
        y_split=y_split, physical_ratio=args.physical_ratio)
    review_rows = sample_by_feature_type(
        results, pbh, cbh, args.review_per_layer, True, rng,
        y_split=y_split, physical_ratio=args.physical_ratio)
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
    if y_split > 0:
        print(f"空间分区: Y={y_split:.0f}, 物理区占比目标={args.physical_ratio:.0%}")
        for label, batch_rows in [("auto", auto_rows), ("review", review_rows)]:
            phys = sum(1 for r in batch_rows
                      if _is_physical(r["HANDLE"], pbh, cbh, y_split))
            schem = len(batch_rows) - phys
            print(f"  {label}: 物理区 {phys} + 原理图区 {schem}")
    print(f"{'='*60}")
    print("\n自动接受批分层数(抽到):")
    _print_layer_counts(auto_rows)
    print("\n复核批分层数(抽到):")
    _print_layer_counts(review_rows)
    print("\n下一步: 数据组填 IS_CORRECT(1对/0错/2不确定)+CORRECT_*+NOTE,")
    print("        算 抽检正确率 = IS_CORRECT==1 的数 / 已填非空数。")
    return 0


def _print_layer_counts(rows: list[dict[str, Any]]) -> None:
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

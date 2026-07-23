# -*- coding: utf-8 -*-
"""
close_inspection_loop.py — 抽检闭环薄 CLI(消费已标注 CSV)

四个子命令,复用 cad2gis/inspection.py 的逻辑:
  accuracy        读已标注 CSV → 算抽检正确率(分批+分层+Wilson CI+根因聚类)
  apply           IS_CORRECT=0 行 → 生成规则建议,回写 layer_mapping/default_rules
                  (默认 dry_run,--write 才写真 config;去重不覆盖既有错误规则)
  curve           baseline → 写规则到 config 临时副本 → 重跑 → after,出 before→after
                  (默认只动临时副本不污染真 config;--write 额外持久化真 config)
  heuristic-label 跑 pipeline → 按 evidence 给未标注 CSV 填启发式代理标签
                  (产物强制带 _heuristic,非人工真值,仅验证闭环闭合)

口径:自动率≠正确率。本工具回答"自动接受的那批里到底分对多少"。
无配对真值下,抽检正确率是唯一能落地的"正确率数字"。

用法(项目根):
  # 数据组填完 CSV 后算基线
  python scripts/close_inspection_loop.py accuracy --csv data/output/insp.csv

  # 看会回写哪些规则(不写盘)
  python scripts/close_inspection_loop.py apply --csv data/output/insp.csv

  # 持久化回写规则到真 config
  python scripts/close_inspection_loop.py apply --csv data/output/insp.csv --write

  # before→after 提升曲线(临时副本重跑,不动真 config)
  python scripts/close_inspection_loop.py curve \\
      --input "data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg" \\
      --csv data/output/insp.csv

  # 给未标注 CSV 填启发式代理标签(演示用)
  python scripts/close_inspection_loop.py heuristic-label \\
      --input "data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg" \\
      --csv data/output/insp.csv --out data/output/insp_heuristic.csv
"""
from __future__ import annotations

import argparse
import csv as _csv
import importlib.util
import json
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cad2gis.config import CONFIG_DIR, AppConfig
from cad2gis.inspection import (
    apply_corrections,
    apply_heuristic_labels,
    build_name_to_code,
    compute_accuracy,
    errors_to_corrections,
    load_inspection_csv,
    recompute_against_labels,
)
from cad2gis.pipeline import Pipeline

# 复用 sample_for_inspection.py 的 COLUMNS 列契约(scripts/ 非包,用 importlib 加载)
_spec = importlib.util.spec_from_file_location(
    "_sample_for_inspection", ROOT / "scripts" / "sample_for_inspection.py")
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
COLUMNS = _mod.COLUMNS


def _pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def _print_acc(acc: Dict[str, Any], title: str = "抽检正确率") -> None:
    print(f"\n{title}")
    ov = acc["overall"]
    print(f"总体  {ov['correct']}/{ov['total']} = {_pct(ov['rate'])}"
          f"  (CI {_pct(ov['ci_low'])}~{_pct(ov['ci_high'])})")
    for b in ("auto", "review"):
        s = acc[b]
        print(f"  {b:<6} {s['correct']}/{s['total']} = {_pct(s['rate'])}")
    by_ft = acc.get("by_feature_type") or {}
    if by_ft:
        print("分层:")
        for ft, s in by_ft.items():
            print(f"  {ft:<14} {s['correct']}/{s['total']} = {_pct(s['rate'])}")
    causes = acc.get("error_causes") or {}
    if causes:
        print("错误根因:")
        for note, n in causes.items():
            print(f"  {note:<24} {n}")


# ── accuracy ─────────────────────────────────────────

def cmd_accuracy(args) -> int:
    config = AppConfig().load()
    n2c = build_name_to_code(config)
    rows = load_inspection_csv(args.csv)
    acc = compute_accuracy(rows, n2c)
    print(f"输入: {args.csv}  (已标注 {len(rows)} 条)")
    _print_acc(acc)
    out = Path(args.json_out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(acc, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已写: {out}")
    return 0


# ── apply ────────────────────────────────────────────

def cmd_apply(args) -> int:
    config = AppConfig().load()
    n2c = build_name_to_code(config)
    rows = load_inspection_csv(args.csv)
    corr, skipped = errors_to_corrections(rows, n2c)
    by_type = Counter(c[1]["rule_type"] for c in corr)
    print(f"\n规则回写({args.csv})")
    print(f"错误行 {len(corr) + skipped} → 生成规则 {len(corr)}"
          f" (layer {by_type.get('layer', 0)} / text {by_type.get('text', 0)}"
          f" / geometry {by_type.get('geometry', 0)}), 跳过 {skipped}(查不到正确 code)")

    lm = str(CONFIG_DIR / "layer_mapping.csv")
    rules = str(CONFIG_DIR / "default_rules.json")
    log = str(CONFIG_DIR / "active_learning_feedback.jsonl")
    res = apply_corrections(corr, log, lm, rules, apply=args.write)
    if args.write:
        print(f"已写入真 config: layer {res['applied']['layer']} / "
              f"text {res['applied']['text']} / geometry {res['applied']['geometry']}")
        print("注意:去重按 (source_layer,geometry_type)——既有错误行不覆盖,需手改。")
    else:
        print("dry_run(未写盘)。加 --write 持久化到真 config。")
    return 0


# ── curve ────────────────────────────────────────────

def cmd_curve(args) -> int:
    config = AppConfig().load()
    n2c = build_name_to_code(config)
    rows = load_inspection_csv(args.csv)
    labels_by_handle = {r["HANDLE"]: r for r in rows if r.get("HANDLE")}
    baseline = compute_accuracy(rows, n2c)
    corr, skipped = errors_to_corrections(rows, n2c)
    by_type = Counter(c[1]["rule_type"] for c in corr)

    # 临时 config 副本(不污染真 config)
    tmp = tempfile.mkdtemp(prefix="cad2gis_curve_")
    tmp_config = Path(tmp) / "config"
    shutil.copytree(CONFIG_DIR, tmp_config)
    tmp_log = Path(tmp) / "feedback.jsonl"
    apply_res = apply_corrections(
        corr, str(tmp_log),
        str(tmp_config / "layer_mapping.csv"),
        str(tmp_config / "default_rules.json"),
        apply=True,
    )

    # 重跑(用临时 config)
    new_config = AppConfig(config_dir=str(tmp_config)).load()
    pipe = Pipeline(new_config)
    out_dir = str(Path(tmp) / "run_out")
    print(f"\n重跑 pipeline(临时 config 副本,{tmp_config.name})...")
    ctx = pipe.run(args.input, out_dir, output_format="gpkg")
    after = recompute_against_labels(ctx.semantic_results, labels_by_handle, n2c)

    ov_b = baseline["overall"]
    ov_a = after["overall"]
    delta = ov_a["correct"] - ov_b["correct"]
    pp = (ov_a["rate"] - ov_b["rate"]) * 100

    print(f"\n闭环对比(before→after)")
    print(f"输入: {Path(args.input).name}  抽样 {len(rows)} 条"
          f" (labels {len(labels_by_handle)})")
    print(f"before 总体 {ov_b['correct']}/{ov_b['total']} = {_pct(ov_b['rate'])}")
    print(f"after  总体 {ov_a['correct']}/{ov_a['total']} = {_pct(ov_a['rate'])}")
    print(f"delta  {'+' if delta >= 0 else ''}{delta} ({'+' if pp >= 0 else ''}{pp:.1f}pp)")
    print(f"新增规则(临时副本): layer {apply_res['applied']['layer']} / "
          f"text {apply_res['applied']['text']} / geometry {apply_res['applied']['geometry']}"
          f"  跳过 {skipped}")
    print(f"重跑缺失 handle: {after.get('handles_missing_in_rerun', 0)}")
    if not args.write:
        print("规则只写入临时副本,未动真 config。加 --write 额外持久化。")
    else:
        apply_corrections(corr, str(Path(tmp) / "real_log.jsonl"),
                          str(CONFIG_DIR / "layer_mapping.csv"),
                          str(CONFIG_DIR / "default_rules.json"), apply=True)
        print("已额外持久化到真 config。")

    result = {
        "input": args.input,
        "sample_size": len(rows),
        "before": baseline,
        "after": after,
        "rules_applied": apply_res["applied"],
        "skipped": skipped,
        "temp_config": str(tmp_config),
    }
    out = Path(args.json_out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已写: {out}")
    return 0


# ── heuristic-label ──────────────────────────────────

def cmd_heuristic(args) -> int:
    # 输出文件名强制带 _heuristic
    out_path = Path(args.out)
    if "_heuristic" not in out_path.stem:
        out_path = out_path.with_name(out_path.stem + "_heuristic" + out_path.suffix)

    config = AppConfig().load()
    pipe = Pipeline(config)
    out_dir = str(ROOT / "data" / "output" / "_inspection_run")
    print(f"\n[代理标签·非人工真值] 跑 pipeline 取 evidence...")
    ctx = pipe.run(args.input, out_dir, output_format="gpkg")

    rows = load_inspection_csv(args.csv)
    labeled = apply_heuristic_labels(rows, ctx.semantic_results)

    counts = Counter(r.get("IS_CORRECT", "") or "(空)" for r in labeled)
    n_ignored = sum(1 for r in labeled if "IGNORED_LAYOUT" in (r.get("NOTE") or ""))

    # 写 CSV(沿用 sample_for_inspection 的列)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = _csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        for r in labeled:
            writer.writerow({k: r.get(k, "") for k in COLUMNS})

    print(f"\n已填启发式代理标签 → {out_path}")
    print(f"输入: {Path(args.input).name}  样本 {len(rows)} 条")
    print(f"  IS_CORRECT=1 (语义命中)   {counts.get('1', 0)}")
    print(f"  IS_CORRECT=0 (几何兜底)   {counts.get('0', 0)}")
    print(f"  IS_CORRECT=2 (不确定)     {counts.get('2', 0)}")
    print(f"  IGNORED_LAYOUT 跳过       {n_ignored}")
    print("\n注意:这是 evidence 驱动的代理标签,不是人工抽检真值。")
    print("      仅用于验证闭环物理闭合。真人工复核后替换同一 CSV 即可。")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="抽检闭环薄 CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_acc = sub.add_parser("accuracy", help="算抽检正确率")
    p_acc.add_argument("--csv", required=True, help="已标注 CSV")
    p_acc.add_argument("--json-out", default="data/output/inspection_accuracy.json")
    p_acc.set_defaults(func=cmd_accuracy)

    p_app = sub.add_parser("apply", help="错误行回写规则")
    p_app.add_argument("--csv", required=True, help="已标注 CSV")
    p_app.add_argument("--write", action="store_true", help="写真 config(默认 dry_run)")
    p_app.set_defaults(func=cmd_apply)

    p_cur = sub.add_parser("curve", help="before→after 提升曲线")
    p_cur.add_argument("--input", required=True, help="CAD 输入")
    p_cur.add_argument("--csv", required=True, help="已标注 CSV")
    p_cur.add_argument("--write", action="store_true", help="额外持久化真 config")
    p_cur.add_argument("--json-out", default="data/output/inspection_curve.json")
    p_cur.set_defaults(func=cmd_curve)

    p_heu = sub.add_parser("heuristic-label", help="填启发式代理标签(演示)")
    p_heu.add_argument("--input", required=True, help="CAD 输入")
    p_heu.add_argument("--csv", required=True, help="未标注 CSV")
    p_heu.add_argument("--out", required=True, help="输出 CSV(强制带 _heuristic)")
    p_heu.set_defaults(func=cmd_heuristic)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

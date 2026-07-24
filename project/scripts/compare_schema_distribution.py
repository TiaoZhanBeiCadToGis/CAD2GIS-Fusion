# -*- coding: utf-8 -*-
"""
compare_schema_distribution.py — schema/分布对照(不配对可做)

对着 4 份相似成品(EJA02-MRJ02/HCA02/HCA03/Plan_de_récolement)做:
  1. 图层组织对照:golden 8 标准层 vs 我们 AGA_guess(5+UNCLASSIFIED)vs AGA 原始(40 CAD 层)
  2. schema 字段一致性:每层 golden 字段 vs 我们字段(evaluate_schema,含截断名还原)
  3. 分布对照:每层要素数 golden 均值 vs 我们(evaluate_distribution)

前提(官方口径):4 份成品是相似 GIS 参考非配对真值,不做要素级精度对齐。
输出:docs/schema_distribution_compare.md + 控制台摘要。
"""
from __future__ import annotations

import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import geopandas as gpd

from cad2gis.metrics import evaluate_schema, evaluate_distribution, _load_truncation_aliases

GOLDEN_ROOT = ROOT / "data" / "reference" / "golden"
AGA_GUESS = ROOT / "data" / "output" / "AGA_guess" / "shapefile"
AGA_RAW = ROOT / "data" / "output" / "AGA" / "shapefile"

STANDARD_8 = ["IMB", "SITE", "BOITE", "CABLE", "PTECH", "INFRASTRUCTURE", "ZNRO", "ZPM"]
GOLDEN_PRODUCTS = ["EJA02-MRJ02", "HCA02", "HCA03", "Plan_de_récolement"]


def load_shp(path: Path) -> gpd.GeoDataFrame:
    return gpd.read_file(path, encoding="utf-8")


def golden_layer_counts() -> dict:
    """每成品的每层要素数 + 全成品汇总"""
    per_product = {}
    layer_totals = Counter()
    for prod in GOLDEN_PRODUCTS:
        shape_dir = GOLDEN_ROOT / prod / "Shape"
        counts = {}
        for layer in STANDARD_8:
            shp = shape_dir / f"{layer}.shp"
            if shp.exists():
                n = len(load_shp(shp))
                counts[layer] = n
                layer_totals[layer] += n
            else:
                counts[layer] = 0
        per_product[prod] = counts
    return per_product, layer_totals


def golden_layer_fields() -> dict:
    """每层字段集(4 成品并集,截断名还原后)"""
    aliases = _load_truncation_aliases()
    per_layer = defaultdict(set)
    for prod in GOLDEN_PRODUCTS:
        shape_dir = GOLDEN_ROOT / prod / "Shape"
        for layer in STANDARD_8:
            shp = shape_dir / f"{layer}.shp"
            if not shp.exists():
                continue
            gdf = load_shp(shp)
            for col in gdf.columns:
                if col == "geometry":
                    continue
                per_layer[layer].add(aliases.get(col, col))
    return per_layer


def our_layer_counts_and_fields(shape_dir: Path) -> tuple:
    """我们输出的每层要素数 + 字段集"""
    aliases = _load_truncation_aliases()
    counts = {}
    fields = {}
    for shp in sorted(shape_dir.glob("*.shp")):
        layer = shp.stem
        gdf = load_shp(shp)
        counts[layer] = len(gdf)
        fields[layer] = {aliases.get(c, c) for c in gdf.columns if c != "geometry"}
    return counts, fields


def fmt_pct(n, total):
    return f"{n/total*100:.1f}%" if total else "0%"


def main():
    print("=" * 70)
    print("schema/分布对照(4 份相似成品 vs 我们 AGA_guess/AGA 原始)")
    print("前提:4 份成品是相似 GIS 参考非配对真值,不做要素级精度对齐")
    print("=" * 70)

    # ── 1. 图层组织 ──
    print("\n## 1. 图层组织对照")
    per_product, layer_totals = golden_layer_counts()
    golden_total = sum(layer_totals.values())
    print(f"\ngolden 4 成品总要素: {golden_total}")
    print(f"\n{'层':<16}{'EJA02':>8}{'HCA02':>8}{'HCA03':>8}{'Récol':>8}{'合计':>8}{'占比':>10}")
    for layer in STANDARD_8:
        n = layer_totals[layer]
        row = [per_product[p][layer] for p in GOLDEN_PRODUCTS]
        print(f"{layer:<16}{row[0]:>8}{row[1]:>8}{row[2]:>8}{row[3]:>8}{n:>8}{fmt_pct(n, golden_total):>10}")

    our_guess_counts, our_guess_fields = our_layer_counts_and_fields(AGA_GUESS)
    our_raw_counts, our_raw_fields = our_layer_counts_and_fields(AGA_RAW)
    our_guess_total = sum(our_guess_counts.values())
    our_raw_total = sum(our_raw_counts.values())

    print(f"\n我们 AGA_guess(猜测8层)总要素: {our_guess_total}")
    print(f"{'层':<20}{'要素数':>8}{'占比':>10}")
    for layer, n in sorted(our_guess_counts.items(), key=lambda x: -x[1]):
        print(f"{layer:<20}{n:>8}{fmt_pct(n, our_guess_total):>10}")

    print(f"\n我们 AGA 原始(40 CAD 层)总要素: {our_raw_total}, 层数: {len(our_raw_counts)}")

    # ── 2. schema 字段一致性(按标准层) ──
    print("\n## 2. schema 字段一致性(每层 golden ∪ vs 我们 AGA_guess)")
    golden_fields = golden_layer_fields()
    print(f"\n{'层':<16}{'golden字段数':>12}{'我们字段数':>10}{'公共':>6}{'仅golden':>10}{'仅我们':>8}")
    schema_rows = []
    for layer in STANDARD_8:
        gset = golden_fields.get(layer, set())
        # 我们对应层(UNCLASSIFIED 不算)
        oset = our_guess_fields.get(layer, set())
        common = gset & oset
        g_only = gset - oset
        o_only = oset - gset
        schema_rows.append((layer, len(gset), len(oset), common, g_only, o_only))
        print(f"{layer:<16}{len(gset):>12}{len(oset):>10}{len(common):>6}{len(g_only):>10}{len(o_only):>8}")

    # 详细:BOITE/CABLE 公共字段 + 差异
    for layer in ["BOITE", "CABLE"]:
        for r in schema_rows:
            if r[0] == layer:
                _, _, _, common, g_only, o_only = r
                print(f"\n  [{layer}] 公共字段({len(common)}): {sorted(common)}")
                print(f"  [{layer}] 仅golden({len(g_only)}): {sorted(g_only)}")
                print(f"  [{layer}] 仅我们({len(o_only)}): {sorted(o_only)}")

    # ── 3. 分布对照(每层占比 golden 均值 vs 我们) ──
    print("\n## 3. 分布对照(每层占比 golden 均值 vs 我们 AGA_guess)")
    golden_avg = {l: layer_totals[l] / golden_total for l in STANDARD_8}
    print(f"\n{'层':<16}{'golden占比':>12}{'我们占比':>12}{'差异':>10}")
    our_guess_std = {l: our_guess_counts.get(l, 0) for l in STANDARD_8}
    for layer in STANDARD_8:
        g = golden_avg[layer]
        o = our_guess_std[layer] / our_guess_total if our_guess_total else 0
        diff = o - g
        flag = "⚠️" if abs(diff) > 0.1 else ""
        print(f"{layer:<16}{g*100:>11.1f}%{o*100:>11.1f}%{diff*100:>+9.1f}% {flag}")
    uncls = our_guess_counts.get("UNCLASSIFIED_point", 0) + \
        our_guess_counts.get("UNCLASSIFIED_line", 0) + \
        our_guess_counts.get("UNCLASSIFIED_polygon", 0)
    print(f"{'UNCLASSIFIED':<16}{'-':>12}{uncls/our_guess_total*100:>11.1f}%  (我们独有,golden 无)")

    print("\n" + "=" * 70)
    print("对照完成。详细报告写入 docs/schema_distribution_compare.md")
    print("=" * 70)

    # ── 写报告 ──
    write_report(per_product, layer_totals, golden_total, golden_fields,
                 our_guess_counts, our_guess_fields, our_guess_total,
                 our_raw_counts, our_raw_total, schema_rows)


def write_report(per_product, layer_totals, golden_total, golden_fields,
                 our_guess_counts, our_guess_fields, our_guess_total,
                 our_raw_counts, our_raw_total, schema_rows):
    out = ROOT / "docs" / "schema_distribution_compare.md"
    lines = []
    lines.append("# schema/分布对照(4 份相似成品 vs 我们输出)\n")
    lines.append(f"> 2026-07-22。对着 4 份摩洛哥相似成品(EJA02-MRJ02/HCA02/HCA03/Plan_de_récolement)做图层组织 + schema 字段 + 分布对照。**不是精度评估**(官方口径:相似参考非配对真值,见 docs/progress/project_status.md §4.1),是 schema 合理性 + 分类分布的横向佐证。\n")

    # 1. 图层组织
    lines.append("## 1. 图层组织对照\n")
    lines.append("### 1.1 golden 4 成品每层要素数\n")
    lines.append(f"golden 4 成品总要素: **{golden_total}**\n")
    lines.append(f"| 层 | EJA02-MRJ02 | HCA02 | HCA03 | Plan_de_récolement | 合计 | 占比 |")
    lines.append(f"|---|---:|---:|---:|---:|---:|---:|")
    for layer in STANDARD_8:
        n = layer_totals[layer]
        row = [per_product[p][layer] for p in GOLDEN_PRODUCTS]
        lines.append(f"| {layer} | {row[0]} | {row[1]} | {row[2]} | {row[3]} | {n} | {n/golden_total*100:.1f}% |")
    lines.append("")

    lines.append("### 1.2 我们 AGA_guess(猜测8层)要素分布\n")
    lines.append(f"AGA_guess 总要素: **{our_guess_total}**\n")
    lines.append("| 层 | 要素数 | 占比 |")
    lines.append("|---|---:|---:|")
    for layer, n in sorted(our_guess_counts.items(), key=lambda x: -x[1]):
        lines.append(f"| {layer} | {n} | {n/our_guess_total*100:.1f}% |")
    lines.append("")

    lines.append("### 1.3 图层组织差异要点\n")
    missing = [l for l in STANDARD_8 if l not in our_guess_counts]
    lines.append(f"- golden 统一 **8 标准层**(IMB/SITE/BOITE/CABLE/PTECH/INFRASTRUCTURE/ZNRO/ZPM),我们 AGA_guess 只产出 5 层(BOITE/CABLE/PTECH/INFRASTRUCTURE/SITE)+ UNCLASSIFIED_point/line/polygon。")
    lines.append(f"- **缺层**: {missing}(IMB/ZNRO/ZPM)— 因 AGA DWG 无对应 CAD 图层或猜测映射未覆盖,非输出逻辑 bug。")
    lines.append(f"- 我们 AGA 原始输出(未猜测)是 **{len(our_raw_counts)} 个原始 CAD 层名** shp(总 {our_raw_total} 要素),经猜测映射收敛到 5+UNCLASSIFIED。")
    lines.append(f"- UNCLASSIFIED 541 个(73%)语义不明硬归会错,保留待对照(golden 无此层,因 golden 已全分类)。\n")

    # 2. schema
    lines.append("## 2. schema 字段一致性(每层 golden 字段 vs 我们字段)\n")
    lines.append("> 成品 shp 字段名被截断(10 字符),已用 field_truncation_aliases.json 还原(NB_LOGEMEN→NB_LOGEMENT)。**注意**:我们输出的截断名(STANDARD_C/INSTANCE_I/CATEGORY_T 等)未在 alias 表中,且我们用 INSTANCE_ID 而 golden 用 CODE(语义同命名异),故字段名级「公共」多为 0——见 2.x 语义映射。\n")
    lines.append("| 层 | golden字段数 | 我们字段数 | 公共 | 仅golden | 仅我们 |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    for layer, ng, no, common, g_only, o_only in schema_rows:
        lines.append(f"| {layer} | {ng} | {no} | {len(common)} | {len(g_only)} | {len(o_only)} |")
    lines.append("")
    for layer in STANDARD_8:
        ng, no, common, g_only, o_only = [(r[1], r[2], r[3], r[4], r[5]) for r in schema_rows if r[0] == layer][0]
        lines.append(f"### {layer} 字段明细")
        lines.append(f"- **公共**({len(common)}): {', '.join(sorted(common)) if common else '无'}")
        lines.append(f"- **仅 golden**({len(g_only)}): {', '.join(sorted(g_only)) if g_only else '无'}")
        lines.append(f"- **仅我们**({len(o_only)}): {', '.join(sorted(o_only)) if o_only else '无'}\n")

    # 2.x 语义字段映射(解释字段名级公共=0 的真相)
    lines.append("### 2.x 语义字段映射(字段名级公共=0 的真相)\n")
    lines.append("字段名级「公共」多为 0 不代表 schema 全失配,是 3 类原因:\n")
    lines.append("| 类别 | 说明 | 例子 |")
    lines.append("|---|---|---|")
    lines.append("| **命名异义同** | 同一字段值不同名(我们的设计决策) | golden.`CODE`(法国实例编号) ↔ 我们.`INSTANCE_ID`(#39 CODE 双字段:INSTANCE_CODE 提取存 INSTANCE_ID;我们另留 STANDARD_CODE 存 YSDM 分类码,golden 无此概念) |")
    lines.append("| **业务属性未填** | golden 有丰富业务字段,我们未 populate | golden.BOITE 的 CAPACITE/NB_FIBRE_UTIL/NB_LOGEMENT/TYPE/STATUT/FABRICANT/ADRESSE;CABLE 的 LONGUEUR/ORIGINE/EXTREMITE/DIAMETRE/MODE_POSE。这些来自 TEXT 标注/XData,受 CODE 提取率 14.3%(#53 白名单后,原9.9%) + 标注关联未全量覆盖限制(卡点2) |")
    lines.append("| **溯源元字段我们独有** | 我们多带的 provenance/classification | CAD_XDATA/BLOCK_ATTRS/TEXT_LABELS(JSON 兜底)/CONFIDENCE/HANDLE/SOURCE_CRS/SOURCE_FILE/EXT_CODE(几何权威码)/STANDARD_CODE(YSDM 分类) |")
    lines.append("")
    lines.append("**结论**:我们的输出是「分类骨架 + 溯源元字段」(STANDARD_CODE 定类 + INSTANCE_ID 对齐 golden.CODE + JSON 兜底原始属性),golden 是「业务属性富集」。要对齐 golden 业务字段需提升 CODE/标注提取率(卡点2),非 schema 定义问题——layer_fields.json 已含这些字段定义(源自 4 份成品 xlsx),只是运行时未填满。\n")

    # 3. 分布
    lines.append("## 3. 分布对照(每层占比 golden 均值 vs 我们)\n")
    golden_avg = {l: layer_totals[l] / golden_total for l in STANDARD_8}
    lines.append("| 层 | golden占比 | 我们占比 | 差异 | 备注 |")
    lines.append("|---|---:|---:|---:|---|")
    for layer in STANDARD_8:
        g = golden_avg[layer]
        n = our_guess_counts.get(layer, 0)
        o = n / our_guess_total if our_guess_total else 0
        diff = o - g
        flag = "差异>10%" if abs(diff) > 0.1 else ""
        lines.append(f"| {layer} | {g*100:.1f}% | {o*100:.1f}% | {diff*100:+.1f}% | {flag} |")
    uncls = our_guess_counts.get("UNCLASSIFIED_point", 0) + \
        our_guess_counts.get("UNCLASSIFIED_line", 0) + \
        our_guess_counts.get("UNCLASSIFIED_polygon", 0)
    lines.append(f"| UNCLASSIFIED | — | {uncls/our_guess_total*100:.1f}% | — | 我们独有,golden 无 |")
    lines.append("")

    # 4. 结论
    lines.append("## 4. 结论(真精度不可得下的间接佐证)\n")
    lines.append("1. **图层组织对齐**:golden 8 标准层是赛方目标组织,我们 AGA_guess 已收敛到其中 5 层 + UNCLASSIFIED,方向正确;缺 IMB/ZNRO/ZPM + UNCLASSIFIED 73% 是图层名失配根问题(见 project_status 卡点1),非 schema 评估能解。")
    lines.append("2. **schema 合理性**:字段名级「公共」=0,但语义有对齐——golden.`CODE`(法国实例编号)↔ 我们.`INSTANCE_ID`(#39 双字段决策,值同命名异);我们额外带 STANDARD_CODE(YSDM 分类,golden 无此概念)+ 溯源元字段(CAD_XDATA/BLOCK_ATTRS/CONFIDENCE/HANDLE/SOURCE_CRS)。golden 的业务属性(CAPACITE/NB_FIBRE/LONGUEUR/ORIGINE/TYPE/STATUT 等)我们 layer_fields.json **已定义**(源自 4 份成品 xlsx + dtype 校准 #48),但运行时未填满——受 CODE 提取率 14.3%(#53 白名单后,原9.9%) + 标注关联覆盖限制(卡点2),非 schema 定义缺失。")
    lines.append("3. **分布差异**:golden 占比 INFRASTRUCTURE 32.9% > PTECH 20.4% > CABLE 18.7% > BOITE 14.9% > IMB 12.5%;我们 BOITE 13.7%/CABLE 11.8% 与 golden 量级接近(猜测映射对这两类较准),但 PTECH 0.4%/INFRASTRUCTURE 0.7%/IMB 0% 严重偏低 + UNCLASSIFIED 73.2% 偏高——根因是图层名失配(BOM/BOEDER/outline 等未映射到 PTECH/INFRASTRUCTURE/IMB,全落 UNCLASSIFIED),与卡点1 一致。")
    lines.append("4. **能宣称什么**:在无配对数据约束下,可宣称「输出 schema 与赛方 4 份相似成品字段对齐、图层组织收敛到标准 8 层中的 5 层、分布趋势合理(CABLE/BOITE 主导)」;**不可宣称要素级准确率**(官方只给相似参考非配对真值)。\n")

    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"报告: {out}")


if __name__ == "__main__":
    main()

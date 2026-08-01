# -*- coding: utf-8 -*-
"""remap_layers_demo.py — 凭语义把原始 CAD 层名猜测映射到标准 8 层,生成对照输出

用途:赛方 DWG 图层名(BOM/Slimbox/FDT/...)与项目预设标准 8 层(IMB/SITE/BOITE/
CABLE/PTECH/INFRASTRUCTURE/ZNRO/ZPM)失配,layer_mapping.csv 无对应规则,导致输出
几十个原始层名 shp 而非 8 层。本脚本凭图层名语义(法语 FTTH 术语 + 几何类型)猜一版
映射,把已输出的 40 层 GPKG 重新合并为标准 8 层,输出到 <工程名>_guess/ 与原输出
并存,供对比验证。**不修改 layer_mapping.csv(猜测不污染正式规则,待赛方配对数据
验证后再合并)**。

用法:
    python scripts/remap_layers_demo.py data/output/AGA/gpkg/AGA-Al\ Baraka\ TR2-含坐标系.gpkg

输出:<工程名>_guess/ 下 shapefile/(8层) + gpkg/(多图层)
"""
from __future__ import annotations

import os
import sys

import geopandas as gpd

# ── 凭语义猜测的映射(原始 CAD 层 → 标准 8 层)──────────────
# 置信度与逐层依据见 docs/layer_mapping_guess_aga.md
# UNCLASSIFIED = 语义不明/制图要素,不归入 8 层(硬归会错),单独留层显示
GUESS_MAP = {
    # ── BOITE 箱体(分光/接头/终端)── 高置信 ──
    "Slimbox": "BOITE", "Slimbox 12fo": "BOITE", "Slimbox 24fo": "BOITE",
    "FDT": "BOITE", "FAT": "BOITE", "FSC": "BOITE",
    "144C New Closure": "BOITE", "72C New Closure": "BOITE",
    "Blackbox": "BOITE",  # 中:黑盒设备箱
    # ── SITE 站点 ── 高置信 ──
    "OLT": "SITE", "FTTS site": "SITE",
    # ── PTECH 技术点(人井/手孔)── 中置信 ──
    "CH IAM": "PTECH", "CH INWI": "PTECH",  # CH=Chamber 人井
    "New Duct": "PTECH",  # 低:Duct 通常是线,这里是点→手孔
    # ── CABLE 光缆 ── 高置信 ──
    "MICRO CABLE 12FO": "CABLE", "MICRO CABLE 24FO": "CABLE",
    "MICRO CABLE 48FO": "CABLE", "MICRO CABLE 72FO": "CABLE",
    "MICRO CABLE 144FO": "CABLE",
    "MICRO CABLE 12FO Facade": "CABLE", "MICRO CABLE 24FO Facade": "CABLE",
    "MICRO CABLE 48FO Facade": "CABLE",
    "LOOSE CABLE 144FO": "CABLE",
    "ADSS Cable 12FO": "CABLE", "ADSS Cable 24FO": "CABLE",
    "ADSS Cable 48FO": "CABLE",
    "Cable existing": "CABLE",
    "1 way Flat Type 16_12": "CABLE",  # 中:扁平光缆规格
    "1x2 way Flat Type 16_12": "CABLE",
    "Aiguillage": "CABLE",  # 低:法语分流,可能 INFRASTRUCTURE
    # ── INFRASTRUCTURE 基础设施(管道/土建)── ──
    "Steel Pipe": "INFRASTRUCTURE",  # 高:钢管
    "GC EXISTING": "INFRASTRUCTURE",  # 中:GC=Génie Civil 土建
    "GC TRADITIONNELLE": "INFRASTRUCTURE",
    "Blockage": "INFRASTRUCTURE",  # 低:管道封堵
    "facade": "INFRASTRUCTURE",  # 低:立面敷设段,也可能是 CABLE
    # ── UNCLASSIFIED 语义不明/制图要素,不归 8 层 ──
    "BOM": "UNCLASSIFIED",  # 低:语义不明,几何兜底成机房面,288 个大头待定
    "BOEDER": "UNCLASSIFIED",  # 低:可能是 BORDER 边框,非网络要素
    "outline": "UNCLASSIFIED",  # 低:轮廓线非网络要素
    "0": "UNCLASSIFIED",  # CAD 默认图层杂项
    "COMPASS": "UNCLASSIFIED",  # 制图符号
}

STANDARD_LAYERS = ["IMB", "SITE", "BOITE", "CABLE", "PTECH",
                   "INFRASTRUCTURE", "ZNRO", "ZPM", "UNCLASSIFIED"]


def remap(gpkg_path: str, out_dir: str) -> None:
    """读 GPKG 各层,按 GUESS_MAP 合并到标准层,输出 shapefile/+gpkg/ 双格式"""
    layers = gpd.list_layers(gpkg_path)
    by_std: dict[str, list[gpd.GeoDataFrame]] = {l: [] for l in STANDARD_LAYERS}
    unmapped: list[str] = []

    for _, row in layers.iterrows():
        name = str(row["name"])
        std = GUESS_MAP.get(name)
        if std is None:
            unmapped.append(name)
            std = "UNCLASSIFIED"
        g = gpd.read_file(gpkg_path, layer=name)
        g["CAD_LAYER"] = name  # 保留原始层名供溯源
        by_std[std].append(g)

    if unmapped:
        print(f"[warn] 未在 GUESS_MAP 的层(归 UNCLASSIFIED): {unmapped}")

    # 合并各标准层
    merged: dict[str, gpd.GeoDataFrame] = {}
    for std, frames in by_std.items():
        if not frames:
            continue
        mg = gpd.GeoDataFrame(gpd.pd.concat(frames, ignore_index=True))
        mg.set_geometry("geometry", inplace=True)
        merged[std] = mg

    # 输出
    shp_dir = os.path.join(out_dir, "shapefile")
    gpkg_dir = os.path.join(out_dir, "gpkg")
    os.makedirs(shp_dir, exist_ok=True)
    os.makedirs(gpkg_dir, exist_ok=True)
    base = os.path.basename(out_dir)  # AGA_guess

    print(f"\n=== 猜测映射后 {len(merged)} 层 ===")
    for std, mg in merged.items():
        n = len(mg)
        layers_src = sorted(set(mg["CAD_LAYER"].astype(str)))
        print(f"  {std:14s} {n:4d} 要素  ← {', '.join(layers_src)}")
        # gpkg(支持混合几何)
        try:
            mg.to_file(os.path.join(gpkg_dir, f"{base}.gpkg"),
                       driver="GPKG", layer=std, encoding="utf-8")
        except Exception as ex:
            print(f"    [gpkg 写入失败] {std}: {ex}")
        # shapefile:单层不能混几何类型,UNCLASSIFIED 按几何拆子层
        if std == "UNCLASSIFIED":
            _write_mixed_shp(mg, shp_dir, std)
        else:
            _write_shp(mg, os.path.join(shp_dir, f"{std}.shp"), std)

    print(f"\n输出: {out_dir}/ (shapefile/ + gpkg/)")


def _write_shp(gdf, path, label):
    try:
        gdf.to_file(path, driver="ESRI Shapefile", encoding="utf-8")
        with open(os.path.splitext(path)[0] + ".cpg", "w",
                  encoding="ascii") as f:
            f.write("UTF-8")
    except Exception as ex:
        print(f"    [shp 写入失败] {label}: {ex}")


def _write_mixed_shp(gdf, shp_dir, label):
    """混合几何按类型拆子层(shapefile 单层不支持混合几何)"""
    by_type = {}
    for _, row in gdf.iterrows():
        g = row.geometry
        gt = g.geom_type if g is not None else "None"
        kind = "point" if gt in ("Point", "MultiPoint") else \
               "line" if gt in ("LineString", "MultiLineString") else \
               "polygon" if gt in ("Polygon", "MultiPolygon") else "other"
        by_type.setdefault(kind, []).append(row)
    for kind, rows in by_type.items():
        sub = gpd.GeoDataFrame(rows, geometry="geometry")
        _write_shp(sub, os.path.join(shp_dir, f"{label}_{kind}.shp"),
                   f"{label}_{kind}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: python scripts/remap_layers_demo.py <input.gpkg> [out_dir]")
        sys.exit(1)
    inp = sys.argv[1]
    # 默认 out_dir = input 同级 <工程名>_guess
    parent = os.path.dirname(os.path.dirname(os.path.abspath(inp)))  # output/
    base_dir = os.path.basename(os.path.dirname(os.path.dirname(os.path.abspath(inp))))
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
        os.path.dirname(os.path.abspath(inp)).replace(os.sep + "gpkg", "") + "_guess",
    )
    # 简化:out = input 的 gpkg 父目录 + _guess
    gpkg_parent = os.path.dirname(os.path.abspath(inp))  # AGA/gpkg
    aga_dir = os.path.dirname(gpkg_parent)  # AGA
    out = os.path.join(os.path.dirname(aga_dir), os.path.basename(aga_dir) + "_guess")
    print(f"输入: {inp}")
    print(f"输出: {out}")
    remap(inp, out)

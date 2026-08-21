# -*- coding: utf-8 -*-
"""审计摩洛哥参考模板、交付表、QGIS 工程与真实 DXF 的可用语义证据。

只读工具；输出 JSON 到标准输出或 ``--output``。脚本刻意不依赖 QGIS，
便于在转换前确认源文件中是否仍存在文字、块属性、图例和业务表。
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any, Iterable
from xml.etree import ElementTree as ET

import ezdxf
import geopandas as gpd
from openpyxl import load_workbook


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _nonempty_rows(ws: Any, limit: int = 12) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for row in ws.iter_rows(values_only=True):
        values = [_json_value(v) for v in row]
        if not any(v not in (None, "") for v in values):
            continue
        while values and values[-1] in (None, ""):
            values.pop()
        rows.append(values)
        if len(rows) >= limit:
            break
    return rows


def audit_xlsx(path: Path) -> dict[str, Any]:
    wb = load_workbook(path, read_only=False, data_only=False)
    sheets = []
    for ws in wb.worksheets:
        nonempty = 0
        formulas = 0
        for row in ws.iter_rows():
            for cell in row:
                if cell.value not in (None, ""):
                    nonempty += 1
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    formulas += 1
        sheets.append({
            "name": ws.title,
            "max_row": ws.max_row,
            "max_column": ws.max_column,
            "nonempty_cells": nonempty,
            "formula_cells": formulas,
            "merged_ranges": [str(r) for r in ws.merged_cells.ranges],
            "sample_rows": _nonempty_rows(ws),
        })
    wb.close()
    return {"path": str(path), "sheets": sheets}


def audit_csv(path: Path) -> dict[str, Any]:
    raw = path.read_bytes()
    text = None
    encoding = ""
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            encoding = enc
            break
        except UnicodeDecodeError:
            pass
    rows = list(csv.reader((text or "").splitlines()))
    return {
        "path": str(path),
        "encoding": encoding,
        "row_count": len(rows),
        "rows": rows[:30],
    }


def audit_shapefile(path: Path) -> dict[str, Any]:
    gdf = gpd.read_file(path)
    fields = []
    for name, dtype in gdf.dtypes.items():
        if name == gdf.geometry.name:
            continue
        series = gdf[name]
        sample = [_json_value(v) for v in series.dropna().unique()[:8]]
        fields.append({"name": name, "dtype": str(dtype), "sample": sample})
    return {
        "path": str(path),
        "feature_count": len(gdf),
        "geometry_types": dict(Counter(str(v) for v in gdf.geom_type.dropna())),
        "crs": str(gdf.crs) if gdf.crs else None,
        "fields": fields,
    }


def _xml_local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def audit_qml(path: Path) -> dict[str, Any]:
    root = ET.parse(path).getroot()
    renderer = next((e for e in root.iter() if _xml_local(e.tag) == "renderer-v2"), None)
    labeling = next((e for e in root.iter() if _xml_local(e.tag) == "labeling"), None)
    categories = []
    if renderer is not None:
        for e in renderer.iter():
            if _xml_local(e.tag) == "category":
                categories.append({k: e.attrib.get(k) for k in ("value", "label", "symbol")})
    label_fields = []
    if labeling is not None:
        for e in labeling.iter():
            if _xml_local(e.tag) == "property" and e.attrib.get("key") in {
                "fieldName", "isExpression"
            }:
                label_fields.append(dict(e.attrib))
    return {
        "path": str(path),
        "renderer_type": renderer.attrib.get("type") if renderer is not None else None,
        "renderer_attr": renderer.attrib.get("attr") if renderer is not None else None,
        "categories": categories[:40],
        "label_properties": label_fields[:20],
    }


def audit_qgz(path: Path) -> dict[str, Any]:
    with zipfile.ZipFile(path) as zf:
        qgs_names = [n for n in zf.namelist() if n.lower().endswith(".qgs")]
        if not qgs_names:
            return {"path": str(path), "error": "qgs payload missing"}
        root = ET.fromstring(zf.read(qgs_names[0]))
    layers = []
    for node in root.iter():
        if _xml_local(node.tag) != "maplayer":
            continue
        values: dict[str, Any] = {}
        for child in list(node):
            key = _xml_local(child.tag)
            if key in {"layername", "datasource", "provider", "id"}:
                values[key] = (child.text or "").strip()
        layers.append(values)
    relation_count = sum(1 for e in root.iter() if _xml_local(e.tag) == "relation")
    return {
        "path": str(path),
        "project_payload": qgs_names[0],
        "layer_count": len(layers),
        "layers": layers,
        "relation_count": relation_count,
    }


def _clean_mtext(text: str) -> str:
    return re.sub(r"\\[A-Za-z][^;]*;|[{}]", "", text or "").replace("\\P", "\n").strip()


def audit_dxf(path: Path) -> dict[str, Any]:
    doc = ezdxf.readfile(path)
    spaces = {"Model": doc.modelspace(), **{layout.name: layout for layout in doc.layouts if layout.name != "Model"}}
    space_stats: dict[str, Any] = {}
    all_texts: list[str] = []
    block_refs = []
    for name, space in spaces.items():
        type_counts = Counter(e.dxftype() for e in space)
        layer_counts = Counter(str(e.dxf.layer) for e in space)
        texts = []
        inserts = []
        for e in space:
            if e.dxftype() == "TEXT":
                text = str(e.dxf.text or "").strip()
                if text:
                    texts.append(text)
            elif e.dxftype() == "MTEXT":
                text = _clean_mtext(e.text)
                if text:
                    texts.append(text)
            elif e.dxftype() == "INSERT":
                attrs = {a.dxf.tag: a.dxf.text for a in e.attribs}
                item = {"name": str(e.dxf.name), "layer": str(e.dxf.layer), "attributes": attrs}
                inserts.append(item)
                block_refs.append(item)
        all_texts.extend(texts)
        space_stats[name] = {
            "entity_count": sum(type_counts.values()),
            "entity_types": dict(type_counts.most_common()),
            "top_layers": dict(layer_counts.most_common(30)),
            "text_count": len(texts),
            "text_samples": texts[:80],
            "insert_count": len(inserts),
            "insert_samples": inserts[:40],
        }
    keywords = re.compile(r"(?i)CABLE|FO\b|FIB(?:ER|RE)|LEGEND|ODF|FDT|PBO|BPE|DUCT|TABLE|ROUTE")
    semantic_texts = [t for t in all_texts if keywords.search(t)]
    return {
        "path": str(path),
        "dxf_version": doc.dxfversion,
        "encoding": doc.encoding,
        "layers": [layer.dxf.name for layer in doc.layers],
        "block_definitions": [block.name for block in doc.blocks],
        "spaces": space_stats,
        "text_total": len(all_texts),
        "semantic_text_count": len(semantic_texts),
        "semantic_text_samples": semantic_texts[:250],
        "insert_total": len(block_refs),
        "insert_attribute_keys": dict(Counter(k for b in block_refs for k in b["attributes"])),
    }


def audit_docx(path: Path) -> dict[str, Any]:
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with zipfile.ZipFile(path) as zf:
        root = ET.fromstring(zf.read("word/document.xml"))
    paragraphs = []
    for p in root.findall(".//w:p", ns):
        text = "".join(t.text or "" for t in p.findall(".//w:t", ns)).strip()
        if text:
            paragraphs.append(text)
    tables = []
    for tbl in root.findall(".//w:tbl", ns):
        rows = []
        for tr in tbl.findall("./w:tr", ns):
            cells = []
            for tc in tr.findall("./w:tc", ns):
                cells.append("".join(t.text or "" for t in tc.findall(".//w:t", ns)).strip())
            rows.append(cells)
        tables.append(rows)
    return {"path": str(path), "paragraphs": paragraphs, "tables": tables}


def iter_unique(paths: Iterable[Path]) -> Iterable[Path]:
    seen: set[Path] = set()
    for path in paths:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            yield path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--dxf", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    root = args.root.resolve()
    report: dict[str, Any] = {"root": str(root), "files": {}}
    handlers = {
        ".xlsx": audit_xlsx,
        ".csv": audit_csv,
        ".shp": audit_shapefile,
        ".qml": audit_qml,
        ".qmd": audit_qml,
        ".qgz": audit_qgz,
        ".docx": audit_docx,
    }
    files = [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in handlers]
    for path in iter_unique(files):
        key = str(path.relative_to(root))
        try:
            report["files"][key] = handlers[path.suffix.lower()](path)
        except Exception as exc:  # 审计应继续列出其余资产
            report["files"][key] = {"path": str(path), "error": f"{type(exc).__name__}: {exc}"}
    if args.dxf:
        report["dxf"] = audit_dxf(args.dxf.resolve())

    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload, encoding="utf-8")
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

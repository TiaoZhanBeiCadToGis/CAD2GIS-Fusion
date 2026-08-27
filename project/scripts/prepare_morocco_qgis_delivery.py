# -*- coding: utf-8 -*-
"""Prepare styles and a relative-path QGZ for an isolated Morocco candidate."""

from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
import sqlite3
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from cad2gis.qgis_style_catalog import build_portable_renderer


LAYERS = ["SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO"]


def _official_fields() -> dict[str, list[str]]:
    schema_path = PROJECT_ROOT / "config" / "morocco_template_schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    return {
        layer: list(definition)
        for layer, definition in schema.items()
        if layer in LAYERS
    }


def _find_template_qgz(template_dir: Path) -> Path:
    preferred = Path(template_dir) / "AGA_Morocco.qgz"
    if preferred.is_file():
        return preferred
    matches = sorted(Path(template_dir).glob("*.qgz"))
    if len(matches) != 1:
        raise FileNotFoundError(
            f"Expected AGA_Morocco.qgz or one QGZ in {template_dir}, found {len(matches)}"
        )
    return matches[0]


def _default_qgz_name(gpkg: Path) -> str:
    return f"{Path(gpkg).stem}.qgz"


def _observed_cable_role_capacities(gpkg: Path) -> dict[str, set[int]]:
    observed = {
        "TRANSPORT": set(), "DISTRIBUTION": set(), "RACCORDEMENT": set(),
    }
    with sqlite3.connect(gpkg) as connection:
        rows = connection.execute(
            'SELECT "TYPE_CABLE", "CAPACITE" FROM "CABLE" '
            'WHERE "TYPE_CABLE" IS NOT NULL AND "CAPACITE" IS NOT NULL '
            'GROUP BY "TYPE_CABLE", "CAPACITE"'
        ).fetchall()
    for role, capacity in rows:
        if role in observed:
            observed[role].add(int(capacity))
    return observed


def _replace_renderer(document: ET.Element, renderer: ET.Element) -> None:
    current = document.find("renderer-v2")
    if current is None:
        raise RuntimeError("QGIS style has no renderer-v2")
    index = list(document).index(current)
    document.remove(current)
    document.insert(index, copy.deepcopy(renderer))


def _footprint_renderer(boite_qml: Path, prefix: str, fill: str, outline: str) -> ET.Element:
    root = ET.parse(boite_qml).getroot()
    source = root.find("./renderer-v2/symbols/symbol[@name='0']")
    if source is None:
        raise RuntimeError("BOITE QML has no FDT geometry-generator symbol")
    symbol = copy.deepcopy(source)
    modifier = symbol.find(".//Option[@name='geometryModifier']")
    if modifier is None:
        raise RuntimeError("BOITE QML has no geometryModifier")
    modifier.set(
        "value",
        f'CASE WHEN "COMMENT" LIKE \'{prefix}%\' '
        f'THEN geom_from_wkt(substr("COMMENT", {len(prefix) + 1})) '
        "ELSE buffer($geometry, 0.000003) END",
    )
    fill_layer = symbol.find(".//layer[@class='SimpleFill']/Option")
    if fill_layer is not None:
        for option in fill_layer.findall("Option"):
            if option.get("name") == "color":
                option.set("value", fill)
            elif option.get("name") == "outline_color":
                option.set("value", outline)
    renderer = ET.Element("renderer-v2", {
        "referencescale": "-1", "enableorderby": "0", "symbollevels": "0",
        "type": "singleSymbol", "forceraster": "0",
    })
    symbols = ET.SubElement(renderer, "symbols")
    symbol.set("name", "0")
    symbols.append(symbol)
    ET.SubElement(renderer, "rotation")
    ET.SubElement(renderer, "sizescale")
    return renderer


def _patch_infrastructure_renderer(renderer: ET.Element) -> None:
    """Keep INF above CABLE but make the carrier overlay non-obscuring."""
    for line_layer in renderer.findall(".//layer[@class='SimpleLine']"):
        options = line_layer.find("Option")
        if options is None:
            continue
        for option in options.findall("Option"):
            name = option.get("name")
            if name == "line_width":
                option.set("value", "0.42")
            elif name == "line_style":
                option.set("value", "dash")
            elif name == "line_color":
                components = (option.get("value") or "120,144,156").split(",")[:3]
                option.set("value", ",".join(components + ["90"]))


def _patch_boite_multidimensional_renderer(renderer: ET.Element) -> None:
    """Scope Golden BOITE rules by independent business dimensions.

    The Golden style historically mixed TYPE, MODE_POSE and STATUT.  Keep its
    symbols, but make the rule filters mutually meaningful and add a visible
    fallback for PBO objects whose installation mode is not yet evidenced.
    """
    rules = renderer.find("rules")
    symbols = renderer.find("symbols")
    if rules is None or symbols is None:
        return

    filters = {
        "PBO_IMMEUBLE": '"TYPE" = \'PBO\' AND "MODE_POSE" = \'IMMEUBLE\' AND coalesce("STATUT", \'\') <> \'EN PROJET\'',
        "PBO_CHAMBRE": '"TYPE" = \'PBO\' AND "MODE_POSE" = \'CHAMBRE\' AND coalesce("STATUT", \'\') <> \'EN PROJET\'',
        "PBO_FACADE": '"TYPE" = \'PBO\' AND "MODE_POSE" = \'ANCRAGE FACADE\' AND coalesce("STATUT", \'\') <> \'EN PROJET\'',
        "BPE": '"TYPE" = \'BPE\'',
        "PBO EN ATT": '"TYPE" = \'PBO\' AND "STATUT" = \'EN PROJET\'',
        "PTO": '"TYPE" = \'PTO\'',
        "PBO_AERIEN": '"TYPE" = \'PBO\' AND "MODE_POSE" = \'APPUI\' AND coalesce("STATUT", \'\') <> \'EN PROJET\'',
        "PBO_AUTRE": '"TYPE" = \'PBO\' AND "MODE_POSE" = \'AUTRE\' AND coalesce("STATUT", \'\') <> \'EN PROJET\'',
    }
    by_label = {rule.get("label"): rule for rule in rules.findall("rule")}
    for label, expression in filters.items():
        if label in by_label:
            by_label[label].set("filter", expression)

    if "Unknown installation" in by_label:
        return
    source_symbol = symbols.find("symbol[@name='0']")
    if source_symbol is None:
        return
    symbol_names = {symbol.get("name") for symbol in symbols.findall("symbol")}
    next_name = str(max((int(name) for name in symbol_names if (name or "").isdigit()), default=-1) + 1)
    unknown_symbol = copy.deepcopy(source_symbol)
    unknown_symbol.set("name", next_name)
    for option in unknown_symbol.findall(".//Option"):
        if option.get("name") in {"color", "outline_color"}:
            option.set("value", "128,128,128,255")
    symbols.append(unknown_symbol)
    ET.SubElement(
        rules,
        "rule",
        {
            "key": "{boite-multidim-unknown-installation}",
            "filter": (
                '"TYPE" = \'PBO\' AND coalesce("MODE_POSE", \'\') '
                "NOT IN ('IMMEUBLE','CHAMBRE','ANCRAGE FACADE','APPUI','AUTRE') "
                'AND coalesce("STATUT", \'\') <> \'EN PROJET\''
            ),
            "label": "Unknown installation",
            "symbol": next_name,
        },
    )


def _rule_renderer_from_existing(
    renderer: ET.Element, specifications: list[dict[str, str]],
) -> None:
    """Replace a renderer while reusing its first valid symbol definition."""
    source_symbol = renderer.find("./symbols/symbol")
    if source_symbol is None:
        source_symbol = renderer.find(".//symbol")
    if source_symbol is None:
        raise RuntimeError("QML renderer has no reusable symbol")
    template = copy.deepcopy(source_symbol)
    for child in list(renderer):
        renderer.remove(child)
    renderer.attrib.clear()
    renderer.attrib.update({
        "type": "RuleRenderer", "symbollevels": "0", "forceraster": "0",
        "enableorderby": "0", "referencescale": "-1",
    })
    rules = ET.SubElement(renderer, "rules", {"key": "{cad2gis-multidim-rules}"})
    symbols = ET.SubElement(renderer, "symbols")
    for index, spec in enumerate(specifications):
        symbol = copy.deepcopy(template)
        symbol.set("name", str(index))
        for option in symbol.findall(".//Option"):
            name = option.get("name")
            if name in {"color", "line_color", "fill_color"} and spec.get("color"):
                option.set("value", spec["color"])
            elif name in {"outline_color"} and spec.get("outline_color"):
                option.set("value", spec["outline_color"])
            elif name in {"line_width", "outline_width", "size"} and spec.get("width"):
                option.set("value", spec["width"])
            elif name == "line_style" and spec.get("style"):
                option.set("value", spec["style"])
        symbols.append(symbol)
        ET.SubElement(rules, "rule", {
            "key": f"{{cad2gis-multidim-{index}}}", "symbol": str(index),
            "label": spec["label"], "filter": spec["filter"],
        })


def _patch_layer_multidimensional_renderer(
    layer: str,
    renderer: ET.Element,
    observed_role_capacities: dict[str, set[int]] | None = None,
) -> None:
    """Apply the catalog-driven default business/network renderer in place."""
    replacement = build_portable_renderer(
        layer, "business_network", renderer,
        observed_role_capacities=observed_role_capacities,
    )
    renderer.attrib.clear()
    renderer.attrib.update(replacement.attrib)
    for child in list(renderer):
        renderer.remove(child)
    for child in list(replacement):
        renderer.append(copy.deepcopy(child))


def _patch_project_datasources(root: ET.Element, gpkg_name: str) -> None:
    """Point eight business layers at the relative formal GeoPackage."""
    for map_layer in root.findall("./projectlayers/maplayer"):
        name = map_layer.findtext("layername")
        datasource = map_layer.find("datasource")
        if name in LAYERS and datasource is not None:
            datasource.text = f"../gpkg/{gpkg_name}|layername={name}"


def _patch_official_field_metadata(
    root: ET.Element, official_fields: dict[str, list[str]] | None = None,
) -> None:
    """Keep QGIS form metadata aligned with the competition delivery schema."""
    official_fields = official_fields or _official_fields()
    metadata_sections = {
        "fieldConfiguration", "defaults", "constraints", "constraintExpressions",
        "editable", "labelOnTop", "reuseLastValue", "dataDefinedFieldProperties",
    }
    for map_layer in root.findall("./projectlayers/maplayer"):
        layer = map_layer.findtext("layername")
        if layer not in official_fields:
            continue
        ordered = official_fields[layer]
        allowed = set(ordered)

        configuration = map_layer.find("fieldConfiguration")
        if configuration is not None:
            existing = {node.get("name"): node for node in configuration.findall("field")}
            for node in list(configuration):
                configuration.remove(node)
            for field in ordered:
                node = existing.get(field)
                if node is None:
                    node = ET.Element("field", {"name": field, "configurationFlags": "None"})
                    widget = ET.SubElement(node, "editWidget", {"type": "TextEdit"})
                    config = ET.SubElement(widget, "config")
                    ET.SubElement(config, "Option")
                configuration.append(node)

        aliases = map_layer.find("aliases")
        if aliases is None:
            aliases = ET.SubElement(map_layer, "aliases")
        for node in list(aliases):
            aliases.remove(node)
        for index, field in enumerate(ordered):
            ET.SubElement(
                aliases, "alias", {"field": field, "index": str(index), "name": field},
            )

        for section in list(map_layer):
            if section.tag not in metadata_sections or section.tag == "fieldConfiguration":
                continue
            for node in list(section):
                field = node.get("field") or node.get("name")
                if field and field not in allowed:
                    section.remove(node)
        form = map_layer.find("attributeEditorForm")
        if form is not None:
            for node in list(form.iter("attributeEditorField")):
                if node.get("name") not in allowed:
                    for parent in form.iter():
                        if node in list(parent):
                            parent.remove(node)
                            break


def _patch_layer_tree_feature_counts(root: ET.Element) -> None:
    """Keep static business classifications visible with explicit [0] counts."""
    for layer_node in root.findall(".//layer-tree-layer"):
        if layer_node.get("name") not in LAYERS:
            continue
        custom = layer_node.find("customproperties")
        if custom is None:
            custom = ET.SubElement(layer_node, "customproperties")
        options = custom.find("Option")
        if options is None:
            options = ET.SubElement(custom, "Option")
        options.set("type", "Map")
        count_option = options.find("./Option[@name='showFeatureCount']")
        if count_option is None:
            count_option = ET.SubElement(options, "Option")
        count_option.attrib.update({
            "name": "showFeatureCount", "type": "bool", "value": "true",
        })


def _write_qml_styles(
    shape_dir: Path, template_dir: Path, gpkg: Path | None = None,
) -> dict[str, ET.Element]:
    renderers: dict[str, ET.Element] = {}
    observed = _observed_cable_role_capacities(gpkg) if gpkg else None
    for layer in LAYERS:
        for suffix in (".qml", ".qmd"):
            source = template_dir / f"{layer}{suffix}"
            target = shape_dir / f"{layer}{suffix}"
            if not source.exists():
                continue
            text = source.read_text(encoding="utf-8")
            text = text.replace('name="Asset ID" field="CODE"', 'name="CODE" field="CODE"')
            if suffix == ".qmd":
                target.write_text(text, encoding="utf-8")
                continue
            root = ET.fromstring(text)
            renderer = root.find("renderer-v2")
            if renderer is None:
                raise RuntimeError(f"{layer}.qml has no renderer-v2")
            if layer == "BOITE":
                _patch_boite_multidimensional_renderer(renderer)
            else:
                _patch_layer_multidimensional_renderer(
                    layer, renderer,
                    observed_role_capacities=observed if layer == "CABLE" else None,
                )
            renderers[layer] = copy.deepcopy(renderer)
            target.write_text(
                "<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>\n"
                + ET.tostring(root, encoding="unicode"),
                encoding="utf-8",
            )
            if layer == "CABLE":
                audit_root = ET.fromstring(text)
                audit_renderer = audit_root.find("renderer-v2")
                if audit_renderer is None:
                    raise RuntimeError("CABLE QML has no renderer-v2")
                replacement = build_portable_renderer(
                    "CABLE", "capacity_audit", audit_renderer,
                )
                _replace_renderer(audit_root, replacement)
                (shape_dir / "CABLE_capacity_audit.qml").write_text(
                    "<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>\n"
                    + ET.tostring(audit_root, encoding="unicode"),
                    encoding="utf-8",
                )
    return renderers


def _patch_project_xml(
    xml: str, renderers: dict[str, ET.Element], gpkg_name: str | None = None,
) -> str:
    root = ET.fromstring(xml)
    if gpkg_name:
        _patch_project_datasources(root, gpkg_name)
    _patch_official_field_metadata(root)
    _patch_layer_tree_feature_counts(root)
    for map_layer in root.findall("./projectlayers/maplayer"):
        name = map_layer.findtext("layername")
        if name in renderers:
            _replace_renderer(map_layer, renderers[name])
    title = root.find("title")
    if title is not None:
        project_code = Path(gpkg_name).stem if gpkg_name else "AGA-Morocco"
        title.text = f"{project_code} — Morocco FTTH Delivery"
    return ET.tostring(root, encoding="unicode")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--shape-dir", required=True)
    parser.add_argument("--template-dir", required=True)
    parser.add_argument("--output-name")
    parser.add_argument("--gpkg", help="Strict official GeoPackage used by the portable QGZ")
    args = parser.parse_args()
    shape_dir = Path(args.shape_dir).resolve()
    template_dir = Path(args.template_dir).resolve()
    gpkg_path = Path(args.gpkg).resolve() if args.gpkg else None
    renderers = _write_qml_styles(shape_dir, template_dir, gpkg_path)

    template_qgz = _find_template_qgz(template_dir)
    with zipfile.ZipFile(template_qgz) as source_zip:
        names = source_zip.namelist()
        qgs_name = next(name for name in names if name.lower().endswith(".qgs"))
        xml = source_zip.read(qgs_name).decode("utf-8")
        xml = xml.replace("Asset ID", "CODE")
        gpkg_name = Path(args.gpkg).name if args.gpkg else None
        xml = _patch_project_xml(xml, renderers, gpkg_name)
        output_name = args.output_name or (
            _default_qgz_name(gpkg_path) if gpkg_path else "AGA_Morocco.qgz"
        )
        output_path = shape_dir / output_name
        with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as target_zip:
            for name in names:
                target_zip.writestr(name, xml.encode("utf-8") if name == qgs_name else source_zip.read(name))
    print(output_path.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Declarative QGIS legend catalog for the eight telecom business layers.

This module contains no PyQGIS imports.  It validates presentation metadata
without changing semantic fields or feature geometry and is reusable by the
portable QML/QGZ builder and the live PyQGIS project builder.
"""

from __future__ import annotations

from collections.abc import Mapping
import copy
from pathlib import Path
import re
from typing import Any
import xml.etree.ElementTree as ET

import yaml


EXPECTED_LAYERS = (
    "SITE", "BOITE", "PTECH", "IMB", "CABLE",
    "INFRASTRUCTURE", "ZPM", "ZNRO",
)
CABLE_ROLES = ("TRANSPORT", "DISTRIBUTION", "RACCORDEMENT")
CAPACITY_VALUES = (1, 4, 8, 12, 16, 24, 48, 64, 72, 96, 144, 288)
EXPECTED_VIEWS = ("business_network", "capacity_audit")
_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")


def _default_catalog_path() -> Path:
    return Path(__file__).resolve().parents[1] / "config" / "qgis" / "telecom_legend_catalog.yaml"


def load_legend_catalog(path: Path | None = None) -> dict[str, Any]:
    catalog_path = path or _default_catalog_path()
    catalog = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
    if not isinstance(catalog, dict):
        raise ValueError("QGIS legend catalog must be a mapping")
    validate_legend_catalog(catalog)
    return catalog


def _walk_colors(value: object, location: str = "catalog"):
    if isinstance(value, Mapping):
        for key, item in value.items():
            item_location = f"{location}.{key}"
            if key in {"color", "outline_color"}:
                yield item_location, item
            else:
                yield from _walk_colors(item, item_location)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _walk_colors(item, f"{location}[{index}]")


def _has_unknown(categories: list[Mapping[str, object]]) -> bool:
    return any(str(item.get("value")) == "__UNKNOWN__" for item in categories)


def validate_legend_catalog(catalog: Mapping[str, object]) -> None:
    views = catalog.get("views")
    layers = catalog.get("layers")
    if not isinstance(views, Mapping) or set(views) != set(EXPECTED_VIEWS):
        raise ValueError(f"legend views must be exactly {EXPECTED_VIEWS}")
    if not isinstance(layers, Mapping) or set(layers) != set(EXPECTED_LAYERS):
        raise ValueError(f"legend layers must be exactly {EXPECTED_LAYERS}")

    cable = layers["CABLE"]
    if not isinstance(cable, Mapping):
        raise ValueError("CABLE legend definition must be a mapping")
    capacities = tuple(int(value) for value in cable.get("capacities", []))
    if capacities != CAPACITY_VALUES or len(set(capacities)) != len(capacities):
        raise ValueError(f"CABLE capacities must be ordered exactly as {CAPACITY_VALUES}")
    capacity_styles = cable.get("capacity_styles")
    if not isinstance(capacity_styles, Mapping) or {int(key) for key in capacity_styles} != set(CAPACITY_VALUES):
        raise ValueError("CABLE capacity_styles must cover every exact capacity")
    roles = cable.get("roles")
    if not isinstance(roles, list):
        raise ValueError("CABLE roles must be a list")
    actual_roles = tuple(item.get("value") for item in roles if item.get("value") != "__UNKNOWN__")
    if actual_roles != CABLE_ROLES or not _has_unknown(roles):
        raise ValueError("CABLE roles must contain ordered business roles and an unknown fallback")

    for layer_name, layer in layers.items():
        if not isinstance(layer, Mapping):
            raise ValueError(f"{layer_name} legend definition must be a mapping")
        categories = layer.get("categories")
        if layer_name != "CABLE" and (not isinstance(categories, list) or not categories):
            raise ValueError(f"{layer_name} must declare non-empty categories")
    if len(layers["PTECH"]["categories"]) != 6:
        raise ValueError("PTECH must retain six zero-feature categories")
    if len(layers["ZNRO"]["categories"]) != 3:
        raise ValueError("ZNRO must retain three zero-feature categories")

    for location, color in _walk_colors(catalog):
        if not isinstance(color, str) or not _HEX_COLOR.fullmatch(color):
            raise ValueError(f"invalid color at {location}: {color!r}")


def _rgba(hex_color: str, opacity: float = 1.0) -> str:
    value = hex_color.lstrip("#")
    red, green, blue = (int(value[index:index + 2], 16) for index in (0, 2, 4))
    alpha = max(0, min(255, round(float(opacity) * 255)))
    return f"{red},{green},{blue},{alpha}"


def _line_style(value: str | None) -> str | None:
    return {"dash_dot": "dash dot"}.get(value, value)


def _source_symbol(renderer: ET.Element) -> ET.Element:
    symbol = renderer.find("./symbols/symbol")
    if symbol is None:
        symbol = renderer.find(".//symbol")
    if symbol is None:
        raise RuntimeError("QML renderer has no reusable symbol")
    return copy.deepcopy(symbol)


def _styled_symbol(template: ET.Element, name: str, spec: Mapping[str, object]) -> ET.Element:
    symbol = copy.deepcopy(template)
    symbol.set("name", name)
    color = spec.get("color")
    opacity = float(spec.get("opacity", spec.get("fill_opacity", 1.0)))
    fill = _rgba(str(color), opacity) if color else None
    outline = _rgba(str(spec.get("outline_color", color)), 1.0) if color else None
    width = spec.get("width", spec.get("outline_width"))
    style = _line_style(str(spec.get("line_style"))) if spec.get("line_style") else None
    for option in symbol.findall(".//Option"):
        key = option.get("name")
        if key in {"color", "line_color", "fill_color"} and fill:
            option.set("value", fill)
        elif key == "outline_color" and outline:
            option.set("value", outline)
        elif key in {"line_width", "outline_width", "size"} and width is not None:
            option.set("value", str(width))
        elif key == "line_style" and style:
            option.set("value", style)
    return symbol


def _filter_for_values(field: str, values: list[object]) -> str:
    escaped = [str(value).replace("'", "''") for value in values]
    if len(escaped) == 1:
        return f'"{field}"=\'{escaped[0]}\''
    joined = ",".join(f"'{value}'" for value in escaped)
    return f'"{field}" IN ({joined})'


def _category_filter(layer: str, field: str, spec: Mapping[str, object]) -> str:
    value = str(spec.get("value"))
    values = list(spec.get("values") or [value])
    if layer == "INFRASTRUCTURE" and value == "CONFIRMED_CARRIER_TYPE_PENDING":
        return 'coalesce("TYPE",\'\')=\'\''
    if layer == "INFRASTRUCTURE" and value == "__UNKNOWN__":
        return (
            'coalesce("TYPE",\'\')<>\'\' AND '
            '"TYPE" NOT IN (\'SOUTERRAIN\',\'AERIEN\',\'FACADE\','
            '\'IMMEUBLE\',\'COLONNE MONTANTE\',\'AUTRE\')'
        )
    if value == "__UNKNOWN__":
        known = []
        return f'coalesce("{field}",\'\')=\'\'' if not known else ""
    return _filter_for_values(field, values)


def _new_renderer() -> tuple[ET.Element, ET.Element, ET.Element]:
    renderer = ET.Element("renderer-v2", {
        "type": "RuleRenderer", "symbollevels": "0", "forceraster": "0",
        "enableorderby": "0", "referencescale": "-1",
    })
    rules = ET.SubElement(renderer, "rules", {"key": "{cad2gis-legend-catalog-rules}"})
    symbols = ET.SubElement(renderer, "symbols")
    return renderer, rules, symbols


def _append_rule(
    rules: ET.Element,
    symbols: ET.Element,
    template: ET.Element,
    spec: Mapping[str, object],
    filter_expression: str,
    key: str,
) -> ET.Element:
    name = str(len(symbols))
    symbols.append(_styled_symbol(template, name, spec))
    return ET.SubElement(rules, "rule", {
        "key": f"{{cad2gis-{key}}}", "symbol": name,
        "label": str(spec["label"]), "filter": filter_expression,
    })


def _build_cable_renderer(
    view: str,
    template: ET.Element,
    cable: Mapping[str, object],
    observed_role_capacities: Mapping[str, set[int]] | None = None,
) -> ET.Element:
    renderer, rules, symbols = _new_renderer()
    capacities = [int(value) for value in cable["capacities"]]
    styles = {int(key): value for key, value in cable["capacity_styles"].items()}
    capacity_set = ",".join(str(value) for value in capacities)
    if view == "capacity_audit":
        for capacity in capacities:
            spec = styles[capacity]
            _append_rule(
                rules, symbols, template, spec, f'"CAPACITE"={capacity}',
                f"cable-capacity-{capacity}",
            )
        _append_rule(
            rules, symbols, template, cable["other_capacity"],
            f'coalesce("CAPACITE",0)>0 AND "CAPACITE" NOT IN ({capacity_set})',
            "cable-capacity-other",
        )
        _append_rule(
            rules, symbols, template, cable["unknown_capacity"],
            'coalesce("CAPACITE",0)<=0', "cable-capacity-unknown",
        )
        return renderer

    for role in cable["roles"]:
        role_value = str(role["value"])
        if role_value == "__UNKNOWN__":
            _append_rule(
                rules, symbols, template, role,
                'coalesce("TYPE_CABLE",\'\') NOT IN (\'TRANSPORT\',\'DISTRIBUTION\',\'RACCORDEMENT\')',
                "cable-role-unknown",
            )
            continue
        parent = ET.SubElement(rules, "rule", {
            "key": f"{{cad2gis-cable-role-{role_value.lower()}}}",
            "label": str(role["label"]),
            "filter": f'"TYPE_CABLE"=\'{role_value}\'',
        })
        role_capacities = capacities
        if observed_role_capacities is not None:
            observed = {
                int(value)
                for value in observed_role_capacities.get(role_value, set())
            }
            role_capacities = [value for value in capacities if value in observed]
        for capacity in role_capacities:
            capacity_spec = dict(styles[capacity])
            capacity_spec["color"] = role["color"]
            capacity_spec["line_style"] = role.get("line_style", "solid")
            _append_rule(
                parent, symbols, template, capacity_spec,
                f'"CAPACITE"={capacity}',
                f"cable-{role_value.lower()}-{capacity}",
            )
        other = dict(cable["other_capacity"])
        other["color"] = role["color"]
        role_capacity_set = ",".join(str(value) for value in role_capacities)
        other_filter = 'coalesce("CAPACITE",0)>0'
        if role_capacity_set:
            other_filter += f' AND "CAPACITE" NOT IN ({role_capacity_set})'
        _append_rule(
            parent, symbols, template, other,
            other_filter,
            f"cable-{role_value.lower()}-other",
        )
        unknown = dict(cable["unknown_capacity"])
        unknown["color"] = role["color"]
        _append_rule(
            parent, symbols, template, unknown,
            'coalesce("CAPACITE",0)<=0', f"cable-{role_value.lower()}-unknown",
        )
    return renderer


def build_portable_renderer(
    layer: str,
    view: str,
    source_renderer: ET.Element,
    catalog: Mapping[str, object] | None = None,
    observed_role_capacities: Mapping[str, set[int]] | None = None,
) -> ET.Element:
    """Build a portable renderer without modifying the source element."""
    selected = dict(catalog or load_legend_catalog())
    validate_legend_catalog(selected)
    if layer not in EXPECTED_LAYERS:
        raise ValueError(f"unsupported business layer: {layer}")
    if view not in EXPECTED_VIEWS:
        raise ValueError(f"unsupported legend view: {view}")
    definition = selected["layers"][layer]
    if definition.get("preserve_existing_point_renderer") or definition.get("preserve_existing_multidimensional_renderer"):
        return copy.deepcopy(source_renderer)
    template = _source_symbol(source_renderer)
    if layer == "CABLE":
        return _build_cable_renderer(
            view, template, definition, observed_role_capacities,
        )

    renderer, rules, symbols = _new_renderer()
    field = str(definition["primary_field"])
    categories = definition["categories"]
    known_values: list[str] = []
    for spec in categories:
        if spec["value"] != "__UNKNOWN__":
            known_values.extend(str(item) for item in (spec.get("values") or [spec["value"]]))
    for index, raw_spec in enumerate(categories):
        spec = dict(raw_spec)
        if raw_spec["value"] == "__UNKNOWN__" and layer not in {"INFRASTRUCTURE"}:
            quoted = ",".join(f"'{value}'" for value in known_values)
            expression = (
                f'coalesce("{field}",\'\') NOT IN ({quoted})'
                if quoted else f'coalesce("{field}",\'\')=\'\''
            )
        else:
            expression = _category_filter(layer, field, raw_spec)
        _append_rule(
            rules, symbols, template, spec, expression,
            f"{layer.lower()}-{index}",
        )
    return renderer


def renderer_rule_labels(renderer: ET.Element) -> list[str]:
    return [
        str(rule.get("label"))
        for rule in renderer.findall(".//rule")
        if rule.get("label")
    ]

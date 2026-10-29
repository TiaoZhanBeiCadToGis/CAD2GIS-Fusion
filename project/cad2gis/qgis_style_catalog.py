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
CAPACITY_VALUES = (1, 4, 8, 12, 16, 24, 36, 48, 64, 72, 96, 144, 288)
EXPECTED_VIEWS = ("business_network", "capacity_audit")
POINT_LABEL_LAYERS = ("IMB", "SITE", "BOITE", "PTECH")
_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
IMB_REVIEW_COMMENT_TOKEN = "IMB_REVIEW=PENDING"


def _review_text(value: object) -> str:
    if value is None:
        return ""
    text = str(value).strip().upper()
    if text in {"", "NULL", "NONE", "NAN", "<NA>"}:
        return ""
    return re.sub(r"[\s-]+", "_", text)


def imb_requires_review(record: Mapping[str, object]) -> bool:
    """Return whether an IMB needs exception emphasis on the map.

    ``NOT_VERIFIED`` and ``DERIVED_CANDIDATE`` are normal provenance states,
    not visual anomalies.  Only an unresolved/pending relation, an explicit
    review reason, or a missing service-device reference triggers emphasis.
    """

    for field in (
        "REVIEW_STATUS",
        "SERVICE_RELATION_STATUS",
        "BUILDING_RELATION_STATUS",
        "SEMANTIC_STATUS",
    ):
        status = _review_text(record.get(field))
        if any(marker in status for marker in ("PENDING", "UNRESOLVED", "AMBIGUOUS")):
            return True
    if _review_text(record.get("REVIEW_REASON")):
        return True
    return "BPE_CODE" in record and not _review_text(record.get("BPE_CODE"))


def imb_review_filter_expression(
    available_fields: set[str],
    aliases: Mapping[str, str] | None = None,
) -> str:
    """Build the portable QGIS predicate for exception-only IMB emphasis."""

    fields = {str(field) for field in available_fields}
    alias_map = dict(aliases or {})

    def actual(canonical: str) -> str | None:
        if canonical in fields:
            return canonical
        return next(
            (
                alias
                for alias, target in alias_map.items()
                if target == canonical and alias in fields
            ),
            None,
        )

    clauses: list[str] = []
    comment = actual("COMMENT")
    if comment:
        clauses.append(f'"{comment}" LIKE \'%{IMB_REVIEW_COMMENT_TOKEN}%\'')
    bpe_code = actual("BPE_CODE")
    if bpe_code:
        clauses.append(
            f'coalesce(trim(to_string("{bpe_code}")),\'\')=\'\''
        )
    return "(" + " OR ".join(clauses) + ")" if clauses else "FALSE"


def imb_anomaly_symbol_properties(
    review_expression: str,
    base_style: Mapping[str, object],
    anomaly_style: Mapping[str, object],
) -> dict[str, str]:
    """Return data-defined marker properties without creating a legend class."""

    condition = f"({str(review_expression).strip() or 'FALSE'})"

    def number(style: Mapping[str, object], key: str, default: float) -> str:
        return f"{float(style.get(key, default)):g}"

    normal_color = str(base_style.get("outline_color") or "#FFFFFF").replace("'", "''")
    review_color = str(anomaly_style.get("outline_color") or "#E53935").replace("'", "''")
    return {
        "size": (
            f"if({condition},{number(anomaly_style, 'size', 3.6)},"
            f"{number(base_style, 'size', 2.4)})"
        ),
        "outline_color": (
            f"if({condition},'{review_color}','{normal_color}')"
        ),
        "outline_width": (
            f"if({condition},{number(anomaly_style, 'outline_width', 0.9)},"
            f"{number(base_style, 'outline_width', 0.45)})"
        ),
    }


def point_label_expression(
    layer_name: str,
    feature_count: int,
    available_fields: set[str],
    aliases: Mapping[str, str] | None = None,
) -> str:
    """Choose a portable point label without falling back to long asset IDs.

    The delivery QGZ references Shapefiles, whose strict field schema does not
    carry the richer ``DISPLAY_LABEL`` extension.  Every IMB layer uses the
    source house number or source premise name retained by that schema.
    A small project can have source names without any formal business CODE.
    """

    fields = {str(field) for field in available_fields}
    alias_map = dict(aliases or {})

    def actual(canonical: str) -> str | None:
        if canonical in fields:
            return canonical
        return next(
            (
                alias
                for alias, target in alias_map.items()
                if target == canonical and alias in fields
            ),
            None,
        )

    display = actual("DISPLAY_LABEL")
    if display:
        return display

    code = actual("CODE")
    if str(layer_name).upper() != "IMB":
        return code or ""

    number = actual("NUMERO_VOIE")
    name = actual("NOM_BATIMENT")
    branches: list[str] = []
    if number:
        branches.append(
            f'WHEN "{number}" IS NOT NULL '
            f'AND trim(to_string("{number}")) <> \'\' '
            f'THEN regexp_replace(trim(to_string("{number}")), \'\\\\.0+$\', \'\')'
        )
    if name:
        branches.append(
            f'WHEN coalesce("{name}",\'\') <> \'\' THEN "{name}"'
        )
    if not branches:
        return code or ""
    fallback = f'"{code}"' if code else "''"
    return f"CASE {' '.join(branches)} ELSE {fallback} END"


def point_label_show_expression(
    layer_name: str,
    feature_count: int,
    label_field: str,
) -> str:
    """Keep dense premise labels inspectable without flooding overview maps."""

    label_text = str(label_field).strip()
    if label_text.upper().startswith("CASE"):
        nonempty = f"coalesce(({label_text}),'') <> ''"
    else:
        escaped_field = label_text.replace('"', '""')
        nonempty = f'coalesce("{escaped_field}",\'\') <> \'\''
    return nonempty


def point_label_minimum_scale(layer_name: str, feature_count: int) -> float:
    """Keep source labels eligible; PAL resolves density in the visible map.

    Total project size does not describe the current viewport. A count-based
    scale gate would hide even isolated source-named premises in a large plan.
    """
    return 0.0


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
    display = catalog.get("display")
    views = catalog.get("views")
    layers = catalog.get("layers")
    if not isinstance(display, Mapping):
        raise ValueError("legend display policy must be a mapping")
    for key in ("show_feature_counts", "retain_zero_count_categories"):
        if not isinstance(display.get(key), bool):
            raise ValueError(f"legend display.{key} must be boolean")
    priorities = display.get("point_label_priorities")
    if not isinstance(priorities, Mapping) or set(priorities) != set(POINT_LABEL_LAYERS):
        raise ValueError(
            f"legend display.point_label_priorities must cover exactly {POINT_LABEL_LAYERS}"
        )
    if any(
        isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 10
        for value in priorities.values()
    ):
        raise ValueError("point label priorities must be integers from 0 through 10")
    if priorities["IMB"] <= priorities["BOITE"]:
        raise ValueError("IMB label priority must exceed BOITE label priority")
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
    imb_categories = layers["IMB"]["categories"]
    if len(imb_categories) != 1 or imb_categories[0].get("match_all") is not True:
        raise ValueError("IMB must use one match-all cartographic class")
    imb_anomaly = layers["IMB"].get("anomaly_style")
    if not isinstance(imb_anomaly, Mapping):
        raise ValueError("IMB must declare an anomaly_style mapping")
    for key in ("outline_color", "outline_width", "size"):
        if key not in imb_anomaly:
            raise ValueError(f"IMB anomaly_style must declare {key}")

    for location, color in _walk_colors(catalog):
        if not isinstance(color, str) or not _HEX_COLOR.fullmatch(color):
            raise ValueError(f"invalid color at {location}: {color!r}")


def _normalized(value: object) -> str:
    if value is None:
        return ""
    text = str(value).strip().upper()
    if text in {"NULL", "NONE", "NAN"}:
        return ""
    return re.sub(r"[\s-]+", "_", text)


def _matches_allowed(value: object, allowed: object) -> bool:
    values = allowed if isinstance(allowed, list) else [allowed]
    actual = _normalized(value)
    for candidate in values:
        if str(candidate) == "__EMPTY__" and not actual:
            return True
        if actual == _normalized(candidate):
            return True
    return False


def _matches_category(
    record: Mapping[str, object],
    definition: Mapping[str, object],
    spec: Mapping[str, object],
) -> bool:
    if spec.get("match_all") is True:
        return True
    if str(spec.get("value")) == "__UNKNOWN__":
        return False
    match_any = spec.get("match_any")
    if isinstance(match_any, list):
        return any(
            isinstance(candidate, Mapping) and all(
                _matches_allowed(record.get(str(field)), allowed)
                for field, allowed in candidate.items()
            )
            for candidate in match_any
        )
    match = spec.get("match")
    if isinstance(match, Mapping):
        return all(
            _matches_allowed(record.get(str(field)), allowed)
            for field, allowed in match.items()
        )
    field = str(definition["primary_field"])
    values = spec.get("values") or [spec.get("value")]
    return _matches_allowed(record.get(field), values)


def _expression_value(field: str, value: object) -> str:
    normalized = _normalized(value)
    if not normalized:
        return f'coalesce(trim(to_string("{field}")),\'\')=\'\''
    if isinstance(value, bool):
        return f'"{field}"={1 if value else 0}'
    if isinstance(value, (int, float)):
        return f'"{field}"={value}'
    escaped = str(value).replace("'", "''")
    return f'"{field}"=\'{escaped}\''


def _allowed_filter(field: str, allowed: object) -> str:
    values = allowed if isinstance(allowed, list) else [allowed]
    clauses = []
    for value in values:
        if str(value) == "__EMPTY__":
            clauses.append(f'coalesce(trim(to_string("{field}")),\'\')=\'\'')
        else:
            # QGIS uses SQL three-valued NULL logic.  A raw ``field=value``
            # returns NULL for an empty attribute, and ``NOT(NULL OR ...)``
            # remains NULL instead of reaching the unknown fallback.  Make
            # every positive category predicate explicitly boolean.
            clauses.append(
                f"coalesce(({_expression_value(field, value)}),FALSE)"
            )
    if not clauses:
        return "FALSE"
    return "(" + " OR ".join(clauses) + ")"


def _spec_filter_expression(
    definition: Mapping[str, object],
    spec: Mapping[str, object],
) -> str:
    """Build a reusable semantic filter for one catalog class."""
    if spec.get("match_all") is True:
        return "TRUE"
    match_any = spec.get("match_any")
    if isinstance(match_any, list):
        alternatives = []
        for candidate in match_any:
            if not isinstance(candidate, Mapping):
                continue
            alternatives.append("(" + " AND ".join(
                _allowed_filter(str(field), allowed)
                for field, allowed in candidate.items()
            ) + ")")
        return "(" + " OR ".join(alternatives) + ")" if alternatives else "FALSE"
    match = spec.get("match")
    if isinstance(match, Mapping):
        return "(" + " AND ".join(
            _allowed_filter(str(field), allowed)
            for field, allowed in match.items()
        ) + ")"
    field = str(definition["primary_field"])
    values = spec.get("values") or [spec.get("value")]
    return _allowed_filter(field, values)


def _as_capacity(value: object) -> int | float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number <= 0 or number != number:
        return None
    return int(number) if number.is_integer() else number


def _observed_cable_entries(
    records: list[Mapping[str, object]],
    definition: Mapping[str, object],
    include_empty: bool = False,
) -> list[dict[str, object]]:
    special = list(definition.get("non_optical_classes") or [])
    all_roles = list(definition.get("roles") or [])
    roles = [spec for spec in all_roles if spec.get("value") != "__UNKNOWN__"]
    unknown_role = next(
        (spec for spec in all_roles if spec.get("value") == "__UNKNOWN__"),
        None,
    )
    special_values = {_normalized(spec["value"]) for spec in special}
    role_values = {_normalized(spec["value"]) for spec in roles}
    capacity_styles = {
        int(key): value for key, value in definition["capacity_styles"].items()
    }
    normalized_type = (
        'upper(replace(replace(trim(coalesce("TYPE_CABLE",\'\')),\' \',\'_\'),\'-\',\'_\'))'
    )
    role_sql = ",".join(f"'{value}'" for value in sorted(role_values))
    unknown_role_filter = f"{normalized_type} NOT IN ({role_sql})"
    parents: list[dict[str, object]] = []
    children: list[dict[str, object]] = []

    def append_parent(
        spec: Mapping[str, object],
        group: list[Mapping[str, object]],
        expression: str,
    ) -> None:
        if not group and not include_empty:
            return
        parents.append({
            "label": str(spec["label"]),
            "matching_count": len(group),
            "filter_expression": expression,
            "spec": dict(spec),
            "is_parent": True,
        })

    declared_capacities = [int(value) for value in definition["capacities"]]

    def append_child(
        spec: Mapping[str, object],
        group: list[Mapping[str, object]],
        expression: str,
        parent_label: str,
    ) -> None:
        if not group:
            return
        children.append({
            "label": str(spec["label"]),
            "matching_count": len(group),
            "filter_expression": expression,
            "spec": dict(spec),
            "parent_label": parent_label,
        })

    def append_capacity_children(
        group: list[Mapping[str, object]],
        parent_spec: Mapping[str, object],
        base_filter: str,
        inherit_role_style: bool,
    ) -> None:
        parent_label = str(parent_spec["label"])
        for capacity in declared_capacities:
            capacity_group = [
                record for record in group
                if _as_capacity(record.get("CAPACITE")) == capacity
            ]
            spec = dict(capacity_styles[capacity])
            if inherit_role_style:
                spec["color"] = parent_spec["color"]
                spec["line_style"] = parent_spec.get("line_style", "solid")
            append_child(
                spec, capacity_group,
                f"({base_filter}) AND \"CAPACITE\"={capacity}",
                parent_label,
            )

        observed_other = sorted({
            capacity
            for record in group
            if (capacity := _as_capacity(record.get("CAPACITE"))) is not None
            and capacity not in declared_capacities
        }, key=float)
        for capacity in observed_other:
            spec = dict(definition["other_capacity"])
            spec["label"] = (
                f"{capacity:g} FO"
                if isinstance(capacity, float) else f"{capacity} FO"
            )
            if inherit_role_style:
                spec["color"] = parent_spec["color"]
                spec["line_style"] = parent_spec.get("line_style", "solid")
            capacity_group = [
                record for record in group
                if _as_capacity(record.get("CAPACITE")) == capacity
            ]
            append_child(
                spec, capacity_group,
                f"({base_filter}) AND \"CAPACITE\"={capacity}",
                parent_label,
            )

        unknown_capacity_group = [
            record for record in group
            if _as_capacity(record.get("CAPACITE")) is None
        ]
        unknown_spec = dict(definition["unknown_capacity"])
        if inherit_role_style:
            unknown_spec["color"] = parent_spec["color"]
        append_child(
            unknown_spec, unknown_capacity_group,
            f"({base_filter}) AND coalesce(\"CAPACITE\",0)<=0",
            parent_label,
        )

    role_groups: list[
        tuple[Mapping[str, object], list[Mapping[str, object]], str]
    ] = []
    for spec in roles:
        value = _normalized(spec["value"])
        group = [
            record for record in records
            if _normalized(record.get("TYPE_CABLE")) == value
        ]
        expression = f"{normalized_type}='{value}'"
        role_groups.append((spec, group, expression))
        append_parent(spec, group, expression)

    unknown_records = [
        record for record in records
        if _normalized(record.get("TYPE_CABLE")) not in role_values
    ]
    if unknown_role is not None:
        append_parent(unknown_role, unknown_records, unknown_role_filter)

    for spec, group, expression in role_groups:
        append_capacity_children(
            group, spec, expression, inherit_role_style=True,
        )

    if unknown_role is not None:
        for spec in special:
            value = _normalized(spec["value"])
            group = [
                record for record in unknown_records
                if _normalized(record.get("TYPE_CABLE")) == value
            ]
            append_child(
                spec, group, f"{normalized_type}='{value}'",
                str(unknown_role["label"]),
            )
        optical_unknown = [
            record for record in unknown_records
            if _normalized(record.get("TYPE_CABLE")) not in special_values
        ]
        special_sql = ",".join(
            f"'{value}'" for value in sorted(special_values)
        )
        optical_unknown_filter = unknown_role_filter
        if special_sql:
            optical_unknown_filter += f" AND {normalized_type} NOT IN ({special_sql})"
        append_capacity_children(
            optical_unknown,
            unknown_role,
            optical_unknown_filter,
            inherit_role_style=False,
        )

    return parents + children


def observed_legend_entries(
    layer: str,
    records: list[Mapping[str, object]],
    catalog: Mapping[str, object] | None = None,
    include_empty: bool = False,
) -> list[dict[str, object]]:
    """Return shared legend classes and their actual matching counts.

    The catalog is drawing independent.  Selection is driven solely by the
    actual semantic fields in the output.  ``include_empty`` retains standard
    zero-count classes for QGIS display without manufacturing any feature.
    """
    selected = catalog or load_legend_catalog()
    validate_legend_catalog(selected)
    if layer not in EXPECTED_LAYERS:
        raise ValueError(f"unsupported business layer: {layer}")
    definition = selected["layers"][layer]
    plain_records = [dict(record) for record in records]
    if layer == "CABLE":
        return _observed_cable_entries(
            plain_records, definition, include_empty=include_empty,
        )

    categories = list(definition["categories"])
    retain_empty = bool(include_empty)
    unknown = next(
        (spec for spec in categories if spec.get("value") == "__UNKNOWN__"),
        None,
    )
    groups: list[tuple[Mapping[str, object], list[Mapping[str, object]]]] = [
        (spec, []) for spec in categories if spec.get("value") != "__UNKNOWN__"
    ]
    unknown_records: list[Mapping[str, object]] = []
    for record in plain_records:
        for spec, group in groups:
            if _matches_category(record, definition, spec):
                group.append(record)
                break
        else:
            unknown_records.append(record)

    raw_expressions: list[str] = []
    entries = []
    for spec, group in groups:
        raw_expression = _spec_filter_expression(definition, spec)
        expression = raw_expression
        if raw_expressions:
            expression = (
                f"({raw_expression}) AND NOT ("
                + " OR ".join(raw_expressions)
                + ")"
            )
        raw_expressions.append(raw_expression)
        if not group and not retain_empty:
            continue
        entry = {
            "label": str(spec["label"]),
            "matching_count": len(group),
            "filter_expression": expression,
            "spec": dict(spec),
        }
        if spec.get("parent_label"):
            entry["parent_label"] = str(spec["parent_label"])
        entries.append(entry)
    if unknown is not None and (unknown_records or retain_empty):
        unknown_filter = (
            "NOT (" + " OR ".join(raw_expressions) + ")"
            if raw_expressions else "TRUE"
        )
        entries.append({
            "label": str(unknown["label"]),
            "matching_count": len(unknown_records),
            "filter_expression": unknown_filter,
            "spec": dict(unknown),
        })
    return entries


def resolve_qgis_filter_expression(
    expression: str,
    available_fields: set[str],
    field_aliases: Mapping[str, str] | None = None,
    comment_fields: set[str] | None = None,
) -> str:
    """Resolve canonical catalog fields against a Shapefile schema.

    Shapefile truncation aliases and KEY=VALUE evidence retained in COMMENT
    are presentation adapters only; they do not rewrite the business data.
    """
    resolved = str(expression)
    inverse_aliases: dict[str, str] = {}
    for short, canonical in (field_aliases or {}).items():
        if short in available_fields and canonical not in inverse_aliases:
            inverse_aliases[str(canonical)] = str(short)
    retained_comment_fields = set(comment_fields or set())
    referenced = sorted(
        set(re.findall(r'"([A-Za-z][A-Za-z0-9_]*)"', resolved)),
        key=len,
        reverse=True,
    )
    for field in referenced:
        if field in available_fields:
            continue
        alias = inverse_aliases.get(field)
        if alias:
            resolved = resolved.replace(f'"{field}"', f'"{alias}"')
            continue
        empty_pattern = re.escape(
            f'coalesce(trim(to_string("{field}")),\'\')=\'\''
        )
        if field in retained_comment_fields and "COMMENT" in available_fields:
            resolved = re.sub(
                empty_pattern,
                f'"COMMENT" NOT LIKE \'%{field}=%\'',
                resolved,
            )
            equality = re.compile(rf'"{re.escape(field)}"=\'([^\']*)\'')
            resolved = equality.sub(
                lambda match: (
                    f'"COMMENT" LIKE \'%{field}='
                    f'{match.group(1).replace("%", "%%")}%\''
                ),
                resolved,
            )
        else:
            resolved = re.sub(empty_pattern, "TRUE", resolved)
            resolved = re.sub(
                rf'"{re.escape(field)}"=\'[^\']*\'', "FALSE", resolved,
            )
    return resolved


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
        elif key == "name" and spec.get("shape"):
            option.set("value", str(spec["shape"]))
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
    if spec.get("match_all") is True:
        return "TRUE"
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

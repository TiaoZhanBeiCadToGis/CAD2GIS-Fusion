"""Validate the closed, source-only drawing-family configuration schema."""
from __future__ import annotations

import re
from string import Formatter


def _fail(path, reason):
    raise ValueError(f"Invalid family setting / forbidden project fact at {path}: {reason}")


def _string(value, path):
    if not isinstance(value, str) or not value.strip():
        _fail(path, "expected nonempty string")


def _boolean(value, path):
    if type(value) is not bool:
        _fail(path, "expected boolean, without string/numeric coercion")


def _strings(value, path):
    if not isinstance(value, list):
        _fail(path, "expected string list")
    for index, item in enumerate(value):
        _string(item, f"{path}[{index}]")


def _pattern(value, path):
    _string(value, path)
    try:
        re.compile(value)
    except re.error as exc:
        _fail(path, f"invalid regular expression: {exc}")


def _patterns(value, path):
    _strings(value, path)
    for item in value:
        _pattern(item, path)


def _enum(*choices):
    def validate(value, path):
        _string(value, path)
        if value not in choices:
            _fail(path, f"expected one of {choices}")
    return validate


def _enum_list(*choices):
    def validate(value, path):
        _strings(value, path)
        if any(item not in choices for item in value):
            _fail(path, f"list contains values outside {choices}")
    return validate


def _false(value, path):
    _boolean(value, path)
    if value:
        _fail(path, "source grammar cannot generate standard asset codes")


def _positive_integer(value, path):
    if type(value) is not int or value < 1:
        _fail(path, "expected positive integer")


def _template(value, path):
    _string(value, path)
    try:
        parts = list(Formatter().parse(value))
    except ValueError as exc:
        _fail(path, str(exc))
    fields = [field for _, field, _, _ in parts if field is not None]
    if not fields or any(field not in {"type", "capacity"} for field in fields):
        _fail(path, "only source type/capacity template parameters are permitted")
    if any(spec or conversion for _, _, spec, conversion in parts):
        _fail(path, "format conversions and nested format specifiers are not permitted")


def _code_template(value, path):
    # Product syntax is reusable; project values cannot be baked into literals.
    _enum("{PREFIX}-{PROJECT_CODE}-{SEQ}", "NRO-{plate_code}", "UNF-NRO-{plate_code}")(value, path)


def _support_class(value, path):
    expected = {"SLING_WIRE": {"from_layer": "CABLE", "target_layer": "INFRASTRUCTURE",
                "target_standard_code": "4204011", "target_type": "AERIEN", "topology_role": "PHYSICAL_SUPPORT"}}
    if value != expected:
        _fail(path, "only evidence-matched non-optical support classification is allowed")


def _closed_mapping(value, validators, path, required=()):
    if not isinstance(value, dict):
        _fail(path, "expected mapping")
    if not set(required).issubset(value):
        _fail(path, "missing required keys")
    for key, child in value.items():
        if key not in validators:
            _fail(f"{path}.{key}", "unknown key")
        validators[key](child, f"{path}.{key}")


_SEMANTIC_ATTRIBUTES = {
    "TYPE": _enum("APPUI"),
    "TYPE_CABLE": _enum("SLING_WIRE", "DROP_DUCT", "FEEDER_CABLE_ROUTE"),
    "TOPOLOGY_ROLE": _enum("PHYSICAL_SUPPORT", "NON_OPTICAL_SUPPORT", "NON_OPTICAL_ROUTE"),
    "CAPACITY_STATUS": _enum("NOT_APPLICABLE"),
}


def _semantic_rules(value, path):
    if not isinstance(value, list):
        _fail(path, "expected semantic rule list")
    for index, row in enumerate(value):
        location = f"{path}[{index}]"
        _closed_mapping(row, {
            "rule_id": _string, "source_layers": _strings,
            "source_layer_patterns": _patterns, "standard_code": _enum("4104011", "4203011"),
            "attributes": lambda v, p: _closed_mapping(v, _SEMANTIC_ATTRIBUTES, p),
        }, location, required=("rule_id", "standard_code", "attributes"))
        if not row.get("source_layers") and not row.get("source_layer_patterns"):
            _fail(location, "source selector is required")
        attributes = row["attributes"]
        if row["standard_code"] == "4104011" and any(key in attributes for key in ("TYPE_CABLE", "CAPACITY_STATUS")):
            _fail(location, "PTECH rule cannot assign cable semantics")
        if row["standard_code"] == "4203011" and "TYPE" in attributes:
            _fail(location, "CABLE rule cannot assign PTECH type")


def _layer_rules(value, path):
    if not isinstance(value, list):
        _fail(path, "expected source layer rule list")
    patterned = path.endswith("confirmed_layer_pattern_rules")
    validators = {"target_code": _enum("4104011", "4203011"), "target_name": _enum("PTECH", "CABLE")}
    validators.update({"pattern": _pattern, "geometry_type": _enum("Point", "LineString")} if patterned else {"layer": _string})
    for index, row in enumerate(value):
        location = f"{path}[{index}]"
        _closed_mapping(row, validators, location, required=validators)
        if {"4104011": "PTECH", "4203011": "CABLE"}[row["target_code"]] != row["target_name"]:
            _fail(location, "target class/code mismatch")
        if patterned and {"PTECH": "Point", "CABLE": "LineString"}[row["target_name"]] != row["geometry_type"]:
            _fail(location, "target class/geometry mismatch")


def _paths(family_id):
    """Exact approved paths, not a recursive name blacklist."""
    def metric_gap(value, path):
        import math
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            _fail(path, 'expected finite non-negative metric gap')
    paths = {
        'telecom_delivery.service_zone_delivery_policy.enabled': _boolean,
        'telecom_delivery.service_zone_delivery_policy.gap_bridge_m': metric_gap,
        'telecom_delivery.service_zone_delivery_policy.closure_gap_m': metric_gap,
        'telecom_delivery.service_zone_delivery_policy.outer_boundary_layers': _strings,
    }
    common_caps = {
        "carrier_network": {"authorized": _boolean, "source_layers": _strings},
        "legend_codebook": {"authorized": _boolean, "evidence_patterns": _patterns},
        "rooted_optical_network": {"authorized": _boolean},
        "service_zone_hierarchy": {"authorized": _boolean, "source_layers": _strings},
        "support_colocation": {"authorized": _boolean, "delivery_relation_types": _enum_list("boite_ptech", "site_cable_endpoint")},
    }
    if family_id == "building_access":
        common_caps.update({
            "terminal_building_service": {"authorized": _boolean, "annotation_patterns": _patterns,
                "boundary_layers": _strings, "service_device_patterns": _patterns,
                "service_device_pattern_fields": _enum_list("block_name", "block_type", "instance_code", "layer", "text_content"),
                "defer_relation_uniqueness_to_resolver": _boolean},
            "schematic_fibre_allocation": {"authorized": _boolean, "evidence_patterns": _patterns},
            "multidimensional_classification": {"authorized": _boolean, "evidence_patterns": _patterns},
        })
        common_caps["rooted_optical_network"]["evidence_patterns"] = _patterns
    else:
        common_caps["homepass_area_service"] = {"authorized": _boolean, "annotation_layers": _strings,
            "defer_relation_uniqueness_to_resolver": _boolean,
            "area_layers": _strings, "service_device_patterns": _patterns,
            "service_device_layers": _strings}
        common_caps["rooted_optical_network"]["source_layers"] = _strings
        for name in ("support_colocation", "carrier_network"):
            common_caps[name]["semantic_rules"] = _semantic_rules
        common_caps["support_colocation"]["source_layers"] = _strings
        prefix = "capabilities.rooted_optical_network.identifier_normalization."
        paths.update({prefix + key: validator for key, validator in {
            "pole_layer_pattern": _pattern, "generate_standard_codes": _false,
            "source_pole_semantics": _boolean, "reject_support_identifiers_as_cable_codes": _boolean,
            "layout_root_identifiers": _boolean,
            "source_asset_pattern": _pattern, "terminal_asset_pattern": _pattern,
        }.items()})
        prefix = "capabilities.legend_codebook.layout_table_rules."
        paths.update({prefix + key: validator for key, validator in {
            "rule_id": _string, "source_layers": _strings, "minimum_candidates": _positive_integer,
        }.items()})
        prefix = "drawing_profiles.indonesia."
        paths.update({prefix + key: validator for key, validator in {
            "allow_long_line_legend_samples": _boolean, "detail_layout_layers": _strings,
            "detail_paper_layouts": _strings, "polygon_layout_layers": _strings,
            "confirmed_layer_rules": _layer_rules, "confirmed_layer_pattern_rules": _layer_rules,
        }.items()})
        prefix = "telecom_delivery."
        paths.update({prefix + key: validator for key, validator in {
            "service_resolution_strategy": _enum("homepass_fat_area"),
            "collapse_retraced_network_routes": _boolean, "require_fat_ptech_colocation": _boolean,
            "homepass_annotation_layers": _strings, "homepass_area_layers": _strings,
            "homepass_service_boite_types": _enum_list("FAT"), "boite_enrichment.named_service_patterns": _patterns,
            "evidence_inference.address_hierarchy.order": _enum_list("COMMUNE", "VILLE", "PROVINCE", "REGION"),
            "evidence_inference.ptech.planned_height_pattern": _pattern,
            "evidence_inference.site.fdt_product_template": _template,
            "evidence_inference.boite.product_template": _template,
            "evidence_inference.homepass.numeric_pattern": _pattern,
            "evidence_inference.homepass.public_patterns": _patterns,
            "evidence_inference.homepass.infer_aerial_from_upstream": _boolean,
            "class_overrides": _support_class,
            "cable_delivery.strategy": _enum("multi_root_downstream_code"),
            "cable_delivery.role_prefixes.TRANSPORT": _enum("CTR"),
            "cable_delivery.role_prefixes.DISTRIBUTION": _enum("CDI"),
            "cable_delivery.role_prefixes.RACCORDEMENT": _enum("CDR"),
            "infrastructure_delivery.code_prefix": _enum("INF"),
            "infrastructure_delivery.code_template": _code_template,
            "infrastructure_delivery.sequence_width": _positive_integer,
        }.items()})
    for name, fields in common_caps.items():
        paths.update({f"capabilities.{name}.{key}": validator for key, validator in fields.items()})
    paths.update({
        "capability_planning.execute_plan": _boolean,
        "capability_planning.enforce_shadow_equivalence": _boolean,
        "telecom_delivery.evidence_inference.zones.relationships.pm_site_types": _enum_list("PM", "FDT", "SRO"),
        "telecom_delivery.evidence_inference.zones.identity.nro_code_template": _code_template,
        "telecom_delivery.evidence_inference.zones.identity.plate_code_patterns": _patterns,
        "telecom_delivery.evidence_inference.zones.identity.match_pm_site_by_code": _boolean,
        "telecom_delivery.status_inference.source_fields": _enum_list("SOURCE_STATUS", "STATUS_LABEL", "SOURCE_LAYER", "LAYER"),
        **{f"telecom_delivery.status_inference.source_terms.{status}": _strings for status in (
            "DEPLOYE", "EN PROJET", "EN COURS DE DEPLOIEMENT",
        )},
    })
    return paths


def validate_family(data):
    if not isinstance(data, dict):
        _fail("family", "expected mapping")
    expected = {"schema_version", "kind", "family_id", "dialect", "settings"}
    if set(data) != expected:
        _fail("family", "only schema_version, kind, family_id, dialect and settings are permitted")
    if type(data["schema_version"]) is not int or data["schema_version"] != 2 or data["kind"] != "family":
        _fail("family", "schema_version 2 and kind family are required")
    dialects = {"homepass_fat": "indonesia", "building_access": "morocco"}
    family_id = data["family_id"]
    if not isinstance(family_id, str) or family_id not in dialects or data["dialect"] != dialects[family_id]:
        _fail("family", "family_id/dialect mismatch")
    validators = _paths(family_id)
    prefixes = {".".join(path.split(".")[:index]) for path in validators for index in range(len(path.split(".")))}

    def visit(node, path=""):
        if path in validators:
            validators[path](node, path)
            return
        if path not in prefixes or not isinstance(node, dict):
            _fail(path or "settings", "unknown path or non-mapping container")
        for key, value in node.items():
            if not isinstance(key, str) or not key or "." in key:
                _fail(path or "settings", "mapping keys must be nonempty strings without flattened path separators")
            visit(value, f"{path}.{key}" if path else key)

    visit(data["settings"])
    return data

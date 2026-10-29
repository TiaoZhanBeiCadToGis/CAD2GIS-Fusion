"""Evidence-selected drawing grammars and byte-bound project facts.

Family recognition is deliberately conservative. A match enables a grammar;
downstream object and topology checks still have to prove each relationship.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import re

import yaml
from shapely.ops import polygonize, unary_union

from .config import CONFIG_DIR, _deep_merge
from .profile_schema import validate_family
from .profile_source_variables import extract_source_variables, bind_source_variables


def _digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest().upper()


def _reference(item):
    return {"handle": str(item.handle), "layer": str(item.layer), "entity_type": str(item.entity_type),
            "geometry_type": item.geometry.geom_type if item.geometry is not None else None}


def _group(items):
    refs = {_key: ref for item in items for ref in [_reference(item)]
            for _key in [json.dumps(ref, sort_keys=True)]}
    return {"count": len(refs), "references": [refs[key] for key in sorted(refs)]}


def _geometry(item, kinds):
    geom = item.geometry
    return geom is not None and not geom.is_empty and geom.is_valid and geom.geom_type in kinds


def _regions(items):
    # Closed polygons, or a closed network of original boundary segments.
    # Never close an open polyline solely because a family was recognized.
    polygons = [p for p in items if _geometry(p, {"Polygon", "MultiPolygon"})]
    lines = [p for p in items if _geometry(p, {"LineString", "MultiLineString"})]
    if lines:
        rings = list(polygonize(unary_union([p.geometry for p in lines])))
        if rings:
            boundary = unary_union([p.boundary for p in rings])
            polygons.extend(p for p in lines if boundary.intersection(p.geometry).length > 0)
    return polygons


def _coherent_region(groups):
    areas = groups["areas"]
    polygons = [p.geometry for p in areas if _geometry(p, {"Polygon", "MultiPolygon"})]
    lines = [p.geometry for p in areas if _geometry(p, {"LineString", "MultiLineString"})]
    if lines:
        polygons.extend(polygonize(unary_union(lines)))
    witnesses = []
    for area in polygons:
        labels = [p for p in groups["labels"] if area.covers(p.geometry)]
        devices = [p for p in groups["devices"] if area.covers(p.geometry)]
        if labels and devices:
            witnesses.extend(labels + devices)
    return witnesses


def detect_family(primitives, annotations):
    """Require labels, coherent regions, devices and optical source vocabulary.

    Optical vocabulary may come from a legend symbol. It is not a declaration
    that its geometry is a physical cable; partitioning still makes that check.
    """
    valid = list(primitives)
    point = lambda p: _geometry(p, {"Point", "MultiPoint"})
    line = lambda p: _geometry(p, {"LineString", "MultiLineString"})
    match = lambda pattern, text: re.search(pattern, str(text or ""), re.I) is not None
    home = {
        "labels": [p for p in annotations if match(r"^Home\s*Number$", p.layer) and match(r"^\s*\d+\s*$", p.text_content)],
        "areas": _regions([p for p in valid if match(r"^FAT\s+AREA(?:\s+FDT\s+\d+)?$", p.layer)]),
        "devices": [p for p in valid if point(p) and match(r"^FAT(?:\s+DWG)?$", p.layer)],
        "optical_routes": [p for p in valid if line(p) and match(r"^FO\s*\d+\s*CORE$", p.layer)],
        "supports": [p for p in valid if point(p) and match(r"(?:^|\s)POLE(?:\s|$)", p.layer)],
    }
    building = {
        "labels": [p for p in annotations if match(r"\bImm\s*\d+", p.text_content)],
        "areas": _regions([p for p in valid if match(r"^outline$", p.layer)]),
        "devices": [p for p in valid if point(p) and match(r"Slimbox|\bPB[O0]\b", f"{p.layer} {p.block_name or ''}")],
        "optical_routes": [p for p in valid if line(p) and match(r"(?:MICRO|LOOSE|ADSS)\s*CABLE\s*\d+\s*FO", p.layer)],
    }
    candidates = []
    for name, groups in (("building_access", building), ("homepass_fat", home)):
        groups["label_device_region"] = _coherent_region(groups)
        evidence = {key: _group(rows) for key, rows in groups.items()}
        missing = [key for key, rows in evidence.items() if not rows["count"]]
        candidates.append({"family_id": name, "matched": not missing, "missing": missing, "evidence": evidence})
    candidates.sort(key=lambda c: (not c["matched"], c["family_id"]))
    matches = [c for c in candidates if c["matched"]]
    return {"version": 1, "status": "MATCHED" if len(matches) == 1 else "AMBIGUOUS" if matches else "INSUFFICIENT_EVIDENCE",
            "selected_family": matches[0]["family_id"] if len(matches) == 1 else None, "candidates": candidates}


def _read(path):
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Profile must contain a mapping: {path}")
    return data


def _linked(root, recipe_path, relative):
    path = (Path(recipe_path).parent / relative).resolve()
    path.relative_to(root.resolve())
    return path


def resolve_parsed_config(config, input_path, primitives, annotations):
    """Clone per source; never attach facts using a filename or a family score."""
    from .reviewed_profiles import resolve_config
    config = resolve_config(config, input_path)
    effective = copy.deepcopy(config)
    root = Path(getattr(config, "_config_dir", None) or CONFIG_DIR)
    detection = detect_family(primitives, annotations)
    trace = {**detection, "merge_order": ["core"], "project_facts": {"status": "NOT_REQUESTED"}, "layers": []}
    recipe = config.get("semantic_profile_recipe")
    requested_family = None
    facts_path = None
    if recipe:
        recipe_path = config.get("semantic_profile_source")
        family_path = _linked(root, recipe_path, recipe["family"])
        requested_family = validate_family(_read(family_path))["family_id"]
        if recipe.get("project_facts"):
            facts_path = _linked(root, recipe_path, recipe["project_facts"])
    else:
        family_path = root / "profile_families" / f"{detection['selected_family']}.yaml"
    selected = detection["selected_family"]
    if not config.get("profile_family_autoload", True):
        selected = None
        trace["status"] = "DISABLED"
    elif requested_family and requested_family != selected:
        trace["status"] = "REQUESTED_FAMILY_CONFLICT"
        selected = None
    trace["selected_family"] = selected
    effective._raw["active_drawing_dialect"] = "generic"
    if selected:
        family = validate_family(_read(family_path))
        settings = copy.deepcopy(family["settings"])
        if selected == "homepass_fat":
            # Bind the reusable layer grammar to names actually observed here.
            layers = sorted({p.layer for p in primitives if re.fullmatch(r"FAT\s+AREA\s+FDT\s+\d+", p.layer, re.I)})
            if not layers:
                layers = sorted({p.layer for p in primitives if re.fullmatch(r"FAT\s+AREA", p.layer, re.I)})
            settings.setdefault("capabilities", {}).setdefault("homepass_area_service", {})["area_layers"] = layers
            settings.setdefault("telecom_delivery", {})["homepass_area_layers"] = layers
            settings["capabilities"].setdefault("service_zone_hierarchy", {})["source_layers"] = layers
            dialect_rules = settings.get("drawing_profiles", {}).get("indonesia", {})
            detail_layers = dialect_rules.get("detail_layout_layers", [])
            dialect_rules["detail_layout_layers"] = list(dict.fromkeys(
                observed for name in detail_layers
                for observed in (layers if re.fullmatch(r"FAT\s+AREA\s+FDT\s+\d+", name, re.I) else [name])
            ))
        effective._raw = _deep_merge(effective._raw, settings)
        effective._raw["active_drawing_dialect"] = family["dialect"]
        trace["merge_order"].append("family")
        trace["layers"].append({"kind": "family", "file": str(family_path.relative_to(root)), "sha256": _digest(family_path)})
    if facts_path:
        facts = _read(facts_path)
        if facts.get("kind") != "project_facts" or not re.fullmatch(r"[0-9A-Fa-f]{64}", str(facts.get("source_sha256", ""))):
            raise ValueError("Project facts require a valid source SHA256")
        allowed_roots = {"capabilities", "telecom_delivery", "drawing_profiles", "source_epsg", "target_epsg"}
        if not isinstance(facts.get("settings"), dict) or set(facts["settings"]) - allowed_roots:
            raise ValueError("Project facts cannot change loader or runtime controls")
        digest = _digest(input_path)
        status = "SOURCE_MISMATCH" if digest != facts["source_sha256"].upper() else "FAMILY_NOT_ACCEPTED" if not selected else "DISABLED" if not config.get("reviewed_drawing_autoload", True) else "APPLIED"
        trace["project_facts"] = {"status": status, "source_sha256": digest, "expected_sha256": facts["source_sha256"].upper()}
        if status == "APPLIED":
            overlay = copy.deepcopy(facts["settings"])
            for crs in ("source_epsg", "target_epsg"):
                if config.get(crs + "_explicit") and crs in overlay and overlay[crs] != config.get(crs):
                    raise ValueError("Project CRS conflicts with explicit source declaration")
            effective._raw = _deep_merge(effective._raw, overlay)
            trace["merge_order"].append("project_facts")
            trace["layers"].append({"kind": "project_facts", "file": str(facts_path.relative_to(root)), "sha256": _digest(facts_path)})
    elif config.get("semantic_profile_pending") is not None:
        # Legacy compatibility is authorized by resolve_config's exact-source
        # registry gate. Apply it last and make that authority visible too.
        legacy_path = Path(config.get("semantic_profile_source"))
        status = "APPLIED" if config.get("reviewed_drawing_autoload", True) else "DISABLED"
        trace["project_facts"] = {"status": status, "format": "legacy_registry_overlay",
                                  "source_sha256": _digest(input_path)}
        if status == "APPLIED":
            effective._raw = _deep_merge(effective._raw, config.get("semantic_profile_pending"))
            trace["merge_order"].append("project_facts")
            trace["layers"].append({"kind": "project_facts", "file": str(legacy_path.relative_to(root.resolve())),
                                     "sha256": _digest(legacy_path)})
    # Explicit recipes and registry autoload must have the same precedence.
    # Wait for the source hash/family checks before deciding whether generic
    # source grammar may replace family defaults. A recipe's mere presence is
    # not authority, but successfully bound facts preserve its reviewed policy.
    if config.get("profile_family_autoload", True) and trace["status"] != "REQUESTED_FAMILY_CONFLICT":
        if trace["project_facts"]["status"] == "APPLIED":
            trace["optical_source_grammar"] = {
                "status": "REVIEWED_SOURCE_RULES_PRESERVED", "authority": "SOURCE_BOUND_PROJECT_FACTS"}
        else:
            from .optical_source_grammar import bind_optical_source_grammar
            trace["optical_source_grammar"] = bind_optical_source_grammar(effective._raw, primitives)
            from .explicit_telecom_vocabulary import bind_explicit_telecom_vocabulary
            trace['explicit_telecom_vocabulary'] = bind_explicit_telecom_vocabulary(effective._raw, primitives)
    trace["source_variables"] = extract_source_variables(primitives)
    bind_source_variables(effective._raw, selected, trace["source_variables"])
    effective._raw["profile_resolution"] = trace
    return effective


def bind_profile_crs(config, context):
    """An embedded CAD coordinate declaration outranks a project configuration."""
    embedded = ((context.stats.get("crs_detection") or {}).get("embedded_geodata") or {}).get("epsg")
    proposed = config.source_epsg
    if embedded and proposed and int(embedded) != proposed:
        raise ValueError("Project source EPSG conflicts with original CAD GEODATA")
    if context.source_epsg is None and proposed:
        context.source_epsg = proposed
    if context.target_epsg is None and config.target_epsg:
        context.target_epsg = config.target_epsg

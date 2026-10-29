"""Topology-backed ZPM partitioning and zone-reference propagation.

The engine is drawing-agnostic: SITE roots and already accepted network
relations drive the result.  Country names, coordinates and source handles are
never used as rules.
"""
from __future__ import annotations

import re
from dataclasses import replace
from typing import Any, Iterable, Mapping, Sequence

from shapely.geometry import MultiPoint, Point
from shapely.ops import unary_union, voronoi_diagram

from .field_evidence import (
    FieldEvidence,
    attach_field_evidence,
    evidence_for,
    invalidate_field_evidence,
)
from .field_enrichment_support import new_report, reconcile, text
from .models import GISFeature
from .project_profile import feature_layer


PREFIX = "FINAL_ZONE_RELATION_"
REFERENCE_FIELDS = {
    "SITE": ("REF_PLAQUE", "REF_NRO"),
    "BOITE": ("REF_PLAQUE", "REF_NRO", "REF_PM"),
    "CABLE": ("REF_PLAQUE", "REF_NRO", "REF_PM"),
    "IMB": ("REF_PLAQUE",),
    "PTECH": ("REF_PLAQUE",),
    "INFRASTRUCTURE": ("REF_PLAQUE",),
}


def _ev(
    field: str,
    value: Any,
    suffix: str,
    refs: Iterable[str],
    *,
    level: str = "TOPOLOGY_STRICT",
    source_type: str = "PROJECT",
    confidence: float = 0.95,
    scope: str = "SERVICE_TREE",
) -> FieldEvidence:
    return FieldEvidence(
        field=field,
        value=value,
        evidence_level=level,
        source_type=source_type,
        rule_id=PREFIX + suffix,
        source_refs=tuple(dict.fromkeys(text(item) for item in refs if text(item))),
        confidence=confidence,
        scope=scope,
    )


def _index(features: Sequence[GISFeature], layer: str) -> dict[str, list[GISFeature]]:
    result: dict[str, list[GISFeature]] = {}
    for feature in features:
        if feature_layer(feature) != layer:
            continue
        code = text(feature.fixed_props.get("CODE"))
        if code:
            result.setdefault(code, []).append(feature)
    return result


def _service_sites(
    features: Sequence[GISFeature], config: Mapping[str, Any],
) -> dict[str, GISFeature]:
    allowed = {
        text(value).upper()
        for value in config.get("pm_site_types") or ("PM", "FDT", "SRO")
        if text(value)
    }
    grouped = _index(features, "SITE")
    return {
        code: rows[0]
        for code, rows in grouped.items()
        if len(rows) == 1
        and (not allowed or text(rows[0].fixed_props.get("TYPE")).upper() in allowed)
    }


def _add_valid_root(
    roots: set[str], value: Any, valid_roots: set[str],
) -> None:
    candidate = text(value)
    if candidate in valid_roots:
        roots.add(candidate)


def _resolve_service_roots(
    features: Sequence[GISFeature], sites: Mapping[str, GISFeature],
) -> dict[str, set[str]]:
    """Resolve roots from formal references without distance guessing."""
    valid_roots = set(sites)
    boxes = _index(features, "BOITE")
    cables = _index(features, "CABLE")
    roots: dict[str, set[str]] = {feature.handle: set() for feature in features}

    for code, site in sites.items():
        roots[site.handle].add(code)
    for feature in features:
        if feature_layer(feature) in {"BOITE", "CABLE"}:
            _add_valid_root(roots[feature.handle], feature.fixed_props.get("REF_PM"), valid_roots)

    # BOITE and CABLE relations form a small dependency cycle.  Iterate only
    # these explicit code links until no new root can be learned.
    for _ in range(4):
        changed = False
        for cable in (item for item in features if feature_layer(item) == "CABLE"):
            before = set(roots[cable.handle])
            for field in ("ORIGINE", "EXTREMITE"):
                code = text(cable.fixed_props.get(field))
                _add_valid_root(roots[cable.handle], code, valid_roots)
                for box in boxes.get(code, []):
                    roots[cable.handle].update(roots[box.handle])
            changed |= before != roots[cable.handle]
        for box in (item for item in features if feature_layer(item) == "BOITE"):
            before = set(roots[box.handle])
            upstream = text(box.fixed_props.get("CABLE_AMONT"))
            for cable in cables.get(upstream, []):
                roots[box.handle].update(roots[cable.handle])
            box_code = text(box.fixed_props.get("CODE"))
            for cable in features:
                if feature_layer(cable) != "CABLE":
                    continue
                if box_code in {
                    text(cable.fixed_props.get("ORIGINE")),
                    text(cable.fixed_props.get("EXTREMITE")),
                }:
                    roots[box.handle].update(roots[cable.handle])
            changed |= before != roots[box.handle]
        if not changed:
            break

    box_by_code = {
        code: rows[0] for code, rows in boxes.items() if len(rows) == 1
    }
    infra_by_code = _index(features, "INFRASTRUCTURE")
    ptech_by_code = _index(features, "PTECH")
    for feature in features:
        layer = feature_layer(feature)
        if layer == "IMB":
            box = box_by_code.get(text(feature.fixed_props.get("BPE_CODE")))
            if box is not None:
                roots[feature.handle].update(roots[box.handle])
        elif layer == "PTECH":
            code = text(feature.fixed_props.get("CODE"))
            for box in (item for item in features if feature_layer(item) == "BOITE"):
                if text(box.fixed_props.get("CODE_PTC")) == code:
                    roots[feature.handle].update(roots[box.handle])
        elif layer == "INFRASTRUCTURE":
            code = text(feature.fixed_props.get("CODE"))
            for cable in (item for item in features if feature_layer(item) == "CABLE"):
                refs = {
                    part.strip()
                    for part in re.split(r"[&,;]", text(cable.fixed_props.get("CODE_INFRA")))
                    if part.strip()
                }
                if code in refs:
                    roots[feature.handle].update(roots[cable.handle])

    # An infrastructure root can identify its exact endpoint supports, but a
    # shared support is allowed to collect multiple roots and remains visible
    # as an explicit conflict for PM-specific fields.
    for infra_code, rows in infra_by_code.items():
        del infra_code
        for infra in rows:
            for field in ("ORIGINE", "EXTREMITE"):
                for pole in ptech_by_code.get(text(infra.fixed_props.get(field)), []):
                    roots[pole.handle].update(roots[infra.handle])
    return roots


def _seed_coordinates(
    features: Sequence[GISFeature], roots: Mapping[str, set[str]], parent,
) -> dict[tuple[float, float], str]:
    candidates: dict[tuple[float, float], set[str]] = {}

    def add(x: float, y: float, root_values: set[str]) -> None:
        point = Point(float(x), float(y))
        if len(root_values) == 1 and parent.covers(point):
            candidates.setdefault((float(x), float(y)), set()).update(root_values)

    for feature in features:
        assigned = roots.get(feature.handle, set())
        geometry = feature.geometry
        if len(assigned) != 1 or geometry is None or geometry.is_empty:
            continue
        if geometry.geom_type == "Point":
            add(geometry.x, geometry.y, assigned)
        elif geometry.geom_type in {"LineString", "LinearRing"}:
            for coordinate in geometry.coords:
                add(coordinate[0], coordinate[1], assigned)
    return {
        coordinate: next(iter(owners))
        for coordinate, owners in candidates.items()
        if len(owners) == 1
    }


def _partition_polygon(parent, seeds: Mapping[tuple[float, float], str]) -> dict[str, Any]:
    if len(seeds) < 2:
        return {}
    points = [Point(coordinate) for coordinate in seeds]
    cells = voronoi_diagram(MultiPoint(points), envelope=parent.envelope, edges=False)
    pieces: dict[str, list[Any]] = {}
    for cell in cells.geoms:
        owners = {
            seeds[(point.x, point.y)]
            for point in points
            if cell.covers(point)
        }
        if len(owners) != 1:
            continue
        clipped = cell.intersection(parent)
        if not clipped.is_empty:
            pieces.setdefault(next(iter(owners)), []).append(clipped)
    return {
        root: unary_union(root_pieces).intersection(parent)
        for root, root_pieces in pieces.items()
        if root_pieces
    }


def _split_parent_zpm(
    features: list[GISFeature],
    sites: Mapping[str, GISFeature],
    roots: Mapping[str, set[str]],
    config: Mapping[str, Any],
    report: dict[str, Any],
    decision_ref: str,
) -> bool:
    zones = [item for item in features if feature_layer(item) == "ZPM"]
    if not config.get("split_multi_root_zpm") or len(zones) != 1 or len(sites) < 2:
        return False
    parent = zones[0]
    geometry = parent.geometry
    plate = text(parent.fixed_props.get("REF_PLAQUE"))
    nro = text(parent.fixed_props.get("REF_NRO"))
    if geometry is None or geometry.is_empty or not plate or not nro:
        report["unresolved"].append({
            "layer": "ZPM", "handle": parent.handle, "field": "GEOMETRY",
            "reason": "PARENT_ZONE_IDENTITY_INCOMPLETE",
        })
        return False

    seeds = _seed_coordinates(features, roots, geometry)
    partitions = _partition_polygon(geometry, seeds)
    if set(partitions) != set(sites) or any(value.is_empty for value in partitions.values()):
        report["unresolved"].append({
            "layer": "ZPM", "handle": parent.handle, "field": "GEOMETRY",
            "reason": "SERVICE_ROOT_PARTITION_INCOMPLETE",
            "expected_roots": sorted(sites), "partitioned_roots": sorted(partitions),
        })
        return False
    combined = unary_union(list(partitions.values()))
    if combined.symmetric_difference(geometry).area > max(1e-12, geometry.area * 1e-9):
        report["unresolved"].append({
            "layer": "ZPM", "handle": parent.handle, "field": "GEOMETRY",
            "reason": "SERVICE_ROOT_PARTITION_HAS_GAPS",
        })
        return False

    replacements: list[GISFeature] = []
    parent_code = text(parent.fixed_props.get("CODE"))
    for root in sorted(sites):
        props = dict(parent.fixed_props)
        clone = replace(
            parent,
            handle=f"{parent.handle}::SERVICE_ROOT::{root}",
            geometry=partitions[root],
            fixed_props=props,
        )
        for field in ("CODE", "REF_PLAQUE", "REF_NRO", "REF_SRO", "REF_PM", "NB_PRISES"):
            invalidate_field_evidence(clone, field)
            clone.fixed_props.pop(field, None)
        clone.fixed_props["SOURCE_ZONE_HANDLE"] = parent.handle
        clone.fixed_props["PARENT_ZONE_CODE"] = parent_code
        refs = (
            f"SOURCE_ZPM:{parent.handle}", f"PARENT_ZONE_CODE:{parent_code}",
            f"SITE:{sites[root].handle}", f"SITE_CODE:{root}", decision_ref,
        )
        proposals = {
            "CODE": _ev("CODE", root, "ZPM_CODE_FROM_UNIQUE_SERVICE_ROOT", refs,
                        source_type="TOPOLOGY", scope="ZONE_SITE_RELATION"),
            "REF_PLAQUE": _ev("REF_PLAQUE", plate, "ZPM_INHERIT_PARENT_PLAQUE", refs,
                               level="RULE_INFERRED", confidence=0.9,
                               scope="PARENT_ZONE_IDENTITY"),
            "REF_NRO": _ev("REF_NRO", nro, "ZPM_INHERIT_PARENT_NRO", refs,
                            level="RULE_INFERRED", confidence=0.9,
                            scope="PARENT_ZONE_IDENTITY"),
            "REF_SRO": _ev("REF_SRO", root, "ZPM_UNIQUE_SERVICE_ROOT", refs,
                            source_type="TOPOLOGY", scope="ZONE_SITE_RELATION"),
            "REF_PM": _ev("REF_PM", root, "ZPM_UNIQUE_SERVICE_ROOT", refs,
                           source_type="TOPOLOGY", scope="ZONE_SITE_RELATION"),
        }
        reconcile(
            clone, proposals,
            ("CODE", "REF_PLAQUE", "REF_NRO", "REF_SRO", "REF_PM"),
            PREFIX, report,
        )
        count = sum(
            int(item.fixed_props.get("NB_LOC_RES") or 0)
            for item in features
            if feature_layer(item) == "IMB" and roots.get(item.handle) == {root}
        )
        if count:
            reconcile(
                clone,
                {"NB_PRISES": _ev(
                    "NB_PRISES", count, "ZPM_SERVICE_ROOT_RESIDENTIAL_COUNT",
                    (*refs, f"SERVICE_ROOT:{root}"), level="RULE_INFERRED",
                    source_type="TOPOLOGY", confidence=0.85,
                    scope="SERVICE_AREA",
                )},
                ("NB_PRISES",), PREFIX, report,
            )
        replacements.append(clone)

    features[:] = [item for item in features if item is not parent] + replacements
    report["split_zpm"] = len(replacements)
    report["replaced_parent_zpm"] = 1
    return True


def _zone_identity_by_root(
    features: Sequence[GISFeature], sites: Mapping[str, GISFeature],
) -> dict[str, tuple[str, str, GISFeature]]:
    result: dict[str, tuple[str, str, GISFeature]] = {}
    for zone in (item for item in features if feature_layer(item) == "ZPM"):
        props = zone.fixed_props
        root = text(props.get("REF_SRO") or props.get("REF_PM") or props.get("CODE"))
        plaque = text(props.get("REF_PLAQUE"))
        nro = text(props.get("REF_NRO"))
        if root in sites and plaque and nro and root not in result:
            result[root] = (plaque, nro, zone)
    return result


def _corroborate_zone_identity(
    identity: Mapping[str, tuple[str, str, GISFeature]],
    sites: Mapping[str, GISFeature],
    report: dict[str, Any],
    decision_ref: str,
) -> None:
    """Complete and evidence an already unique ZPM↔SITE relationship.

    A prior canonical-identity pass may have written the right REF_SRO value
    before field evidence was frozen.  Equality with the unique real SITE is
    corroborating topology evidence, not permission to overwrite a different
    source/manual value.
    """
    for root, (plaque, nro, zone) in identity.items():
        refs = (
            f"ZPM:{zone.handle}", f"SITE:{sites[root].handle}",
            f"SITE_CODE:{root}", decision_ref,
        )
        proposals = {
            "REF_PLAQUE": _ev(
                "REF_PLAQUE", plaque, "ZPM_UNIQUE_SERVICE_ROOT_PLAQUE", refs,
                level="RULE_INFERRED", confidence=0.9,
                scope="ZONE_SITE_RELATION",
            ),
            "REF_NRO": _ev(
                "REF_NRO", nro, "ZPM_UNIQUE_SERVICE_ROOT_NRO", refs,
                level="RULE_INFERRED", confidence=0.9,
                scope="ZONE_SITE_RELATION",
            ),
            "REF_SRO": _ev(
                "REF_SRO", root, "ZPM_UNIQUE_SERVICE_ROOT", refs,
                source_type="TOPOLOGY", scope="ZONE_SITE_RELATION",
            ),
            "REF_PM": _ev(
                "REF_PM", root, "ZPM_UNIQUE_SERVICE_ROOT", refs,
                source_type="TOPOLOGY", scope="ZONE_SITE_RELATION",
            ),
        }
        for field, proposed in proposals.items():
            current = zone.fixed_props.get(field)
            if current not in (None, "") and current == proposed.value:
                if evidence_for(zone, field) is None:
                    attach_field_evidence(zone, proposed)
                    report.setdefault("corroborated", 0)
                    report["corroborated"] += 1
        reconcile(zone, proposals, tuple(proposals), PREFIX, report)


def _propagate_references(
    features: Sequence[GISFeature],
    sites: Mapping[str, GISFeature],
    roots: Mapping[str, set[str]],
    config: Mapping[str, Any],
    report: dict[str, Any],
    decision_ref: str,
) -> None:
    identity = _zone_identity_by_root(features, sites)
    _corroborate_zone_identity(identity, sites, report, decision_ref)
    all_plaques = {value[0] for value in identity.values()}
    all_nros = {value[1] for value in identity.values()}
    unique_root = next(iter(identity)) if len(identity) == 1 else ""

    for feature in features:
        layer = feature_layer(feature)
        if layer not in REFERENCE_FIELDS:
            continue
        candidates = set(roots.get(feature.handle, set()))
        valid_candidates = {root for root in candidates if root in identity}
        proposals: dict[str, FieldEvidence] = {}
        relation_refs = [f"{layer}:{feature.handle}", decision_ref]
        for root in sorted(valid_candidates):
            relation_refs.extend((
                f"SERVICE_ROOT:{root}", f"SITE:{sites[root].handle}",
                f"ZPM:{identity[root][2].handle}",
            ))

        if valid_candidates:
            plaques = {identity[root][0] for root in valid_candidates}
            nros = {identity[root][1] for root in valid_candidates}
        else:
            plaques, nros = set(), set()
        if len(plaques) == 1:
            proposals["REF_PLAQUE"] = _ev(
                "REF_PLAQUE", next(iter(plaques)), "PLAQUE_FROM_SERVICE_TREE",
                relation_refs,
            )
        elif not candidates and config.get("single_nro_fallback") and len(all_plaques) == 1:
            proposals["REF_PLAQUE"] = _ev(
                "REF_PLAQUE", next(iter(all_plaques)), "PLAQUE_FROM_UNIQUE_DRAWING_ZONE",
                (f"{layer}:{feature.handle}", "UNIQUE_DRAWING_PLAQUE", decision_ref),
                level="RULE_INFERRED", confidence=0.8, scope="DRAWING_ZONE",
            )
        if layer in {"SITE", "BOITE", "CABLE"}:
            if len(nros) == 1:
                proposals["REF_NRO"] = _ev(
                    "REF_NRO", next(iter(nros)), "NRO_FROM_SERVICE_TREE",
                    relation_refs,
                )
            elif not candidates and config.get("single_nro_fallback") and len(all_nros) == 1:
                proposals["REF_NRO"] = _ev(
                    "REF_NRO", next(iter(all_nros)), "NRO_FROM_UNIQUE_DRAWING_ZONE",
                    (f"{layer}:{feature.handle}", "UNIQUE_DRAWING_NRO", decision_ref),
                    level="RULE_INFERRED", confidence=0.8, scope="DRAWING_ZONE",
                )
        if layer in {"BOITE", "CABLE"}:
            if len(valid_candidates) == 1:
                root = next(iter(valid_candidates))
                proposals["REF_PM"] = _ev(
                    "REF_PM", root, "PM_FROM_UNIQUE_SERVICE_TREE", relation_refs,
                    source_type="TOPOLOGY",
                )
            elif not candidates and unique_root and config.get("single_pm_fallback"):
                proposals["REF_PM"] = _ev(
                    "REF_PM", unique_root, "PM_FROM_UNIQUE_DRAWING_ROOT",
                    (f"{layer}:{feature.handle}", f"SERVICE_ROOT:{unique_root}", decision_ref),
                    level="RULE_INFERRED", source_type="PROJECT", confidence=0.8,
                    scope="DRAWING_SERVICE_ROOT",
                )
            elif len(candidates) > 1 and not text(feature.fixed_props.get("REF_PM")):
                report["unresolved"].append({
                    "layer": layer, "handle": feature.handle, "field": "REF_PM",
                    "reason": "CONFLICTING_SERVICE_ROOTS",
                    "candidate_roots": sorted(candidates),
                })
        reconcile(feature, proposals, REFERENCE_FIELDS[layer], PREFIX, report)


def enrich_zone_relationships(
    features: list[GISFeature], config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Split multi-root ZPMs and propagate their identity through formal links."""
    settings = dict(config or {})
    report = new_report()
    report.update({"split_zpm": 0, "replaced_parent_zpm": 0})
    decision = text(settings.get("decision_source"))
    if not settings.get("enabled") or not decision:
        return report
    from .service_zone_identity import is_service_range
    ranges = [item for item in features if is_service_range(item)]
    if ranges:
        regular = [item for item in features if not is_service_range(item)]
        report = enrich_zone_relationships(regular, config)
        features[:] = regular + ranges
        report['source_service_ranges_excluded_from_pm_identity'] = len(ranges)
        return report
    decision_ref = f"PROFILE_REVIEW:{decision}"
    sites = _service_sites(features, settings)
    if not sites:
        report["unresolved"].append({
            "layer": "SITE", "handle": "", "field": "CODE",
            "reason": "NO_UNIQUE_SERVICE_ROOT_SITE",
        })
        return report

    roots = _resolve_service_roots(features, sites)
    if _split_parent_zpm(features, sites, roots, settings, report, decision_ref):
        roots = _resolve_service_roots(features, sites)
    _propagate_references(features, sites, roots, settings, report, decision_ref)
    report["root_site_count"] = len(sites)
    report["resolved_feature_roots"] = sum(bool(value) for value in roots.values())
    return report

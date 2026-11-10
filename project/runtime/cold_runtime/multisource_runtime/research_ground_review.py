"""Apply named, reversible assistant visual RESEARCH hypotheses to a copy.

CLI: python research_ground_review.py request.json
Never edits baseline surfaces, road geometry/tolerances, fixed points, model
outputs, or existing endpoint exceptions. Every new hypothesis remains visible
and requires_review; accepted research assumptions are not human/field review.
"""
from __future__ import annotations

import html
import json
import os
import sys
from copy import deepcopy
from hashlib import sha256
from itertools import combinations
from pathlib import Path

from pyproj import Transformer
from shapely import set_precision
from shapely.affinity import affine_transform
from shapely.geometry import GeometryCollection, Point, Polygon, mapping, shape
from shapely.ops import transform, unary_union

FLAGS = {"origin": "ASSISTANT_VISUAL_RESEARCH_THIS_SESSION", "requires_review": True,
         "HUMAN_REVIEWED": False, "human_reviewed": False, "field_verified": False,
         "ground_wall_verified": False, "height_m": None,
         "status": "PROPOSED_REQUIRES_REVIEW", "authorization": "USER_ACCEPTED_RESEARCH_ASSUMPTION"}


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def union(items):
    return unary_union(list(items)) if items else GeometryCollection()


def geometry(features):
    return union([shape(item["geometry"]) for item in features])


def area_only(geom):
    if geom.geom_type in {"Polygon", "MultiPolygon"}:
        return geom
    return union([area_only(part) for part in getattr(geom, "geoms", ()) if part.area > 0])


def feature(code, geom, **properties):
    return {"type": "Feature", "properties": {"CODE": code, **FLAGS, **properties}, "geometry": mapping(geom)}


def collection(features):
    return {"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": "EPSG:32629"}}, "features": features}


def polygon(value):
    geom = shape(value)
    if geom.is_empty or not geom.is_valid or geom.geom_type not in {"Polygon", "MultiPolygon"}:
        raise ValueError("VALID_RESEARCH_POLYGON_REQUIRED")
    return geom


def evidence_for(hypothesis, geom, hash_cache):
    records, coverage = [], []
    def checked(path, expected):
        value = hash_cache.setdefault(str(path), digest(path))
        if value != expected:
            raise ValueError("RESEARCH_EVIDENCE_HASH_MISMATCH:" + str(path))
    for ref in hypothesis.get("evidence", []):
        index = read(ref["crop_index"])
        crop = next(item for item in index["crops"] if item["number"] == ref["crop_number"])
        checked(crop["image"], crop["image_sha256"])
        from shapely.geometry import box
        bounds = crop["window_bounds_32629"]
        coverage.append(box(*bounds))
        record = {"crop_path": crop["image"], "crop_sha256": crop["image_sha256"],
                  "crop_index_path": ref["crop_index"], "crop_index_sha256": digest(ref["crop_index"]),
                  "crop_number": crop["number"], "world_crs": "EPSG:32629", "world_geometry": mapping(geom),
                  "crop_window_bounds_32629": bounds, "sources": {}}
        record["crop_panel_pixel_geometry_1024"] = mapping(affine_transform(geom, [
            1024 / (bounds[2] - bounds[0]), 0, 0, -1024 / (bounds[3] - bounds[1]),
            -bounds[0] * 1024 / (bounds[2] - bounds[0]), bounds[3] * 1024 / (bounds[3] - bounds[1])]))
        for provider, source in crop["sources"].items():
            checked(source["raster_path"], source["raster_sha256"])
            a, b, c, d, e, f = source["source_affine"][:6]
            determinant = a * e - b * d
            if not determinant:
                raise ValueError("NONINVERTIBLE_EVIDENCE_AFFINE")
            projected = transform(Transformer.from_crs(32629, source["raster_crs"], always_xy=True).transform, geom)
            pixels = affine_transform(projected, [e / determinant, -b / determinant, -d / determinant, a / determinant,
                                                  (b * f - c * e) / determinant, (c * d - a * f) / determinant])
            record["sources"][provider] = {**deepcopy(source), "source_pixel_geometry": mapping(pixels),
                                           "positional_accuracy": None}
        if len(record["sources"]) < 2:
            raise ValueError("TWO_SOURCE_CROP_EVIDENCE_REQUIRED")
        records.append(record)
    if not records:
        raise ValueError("RESEARCH_CROP_EVIDENCE_REQUIRED")
    if geom.difference(union(coverage)).area > 1e-6:
        raise ValueError("RESEARCH_GEOMETRY_OUTSIDE_REVIEW_CROPS")
    return records


def checked_refs(refs, hash_cache):
    """Local, packageable source files are content checked, never remote fetched."""
    for ref in refs:
        path = ref.get("path")
        if not path or not ref.get("sha256"):
            raise ValueError("HASHED_LOCAL_SOURCE_REF_REQUIRED")
        if path not in hash_cache:
            hash_cache[path] = digest(path)
        if hash_cache[path] != ref["sha256"]:
            raise ValueError("RESEARCH_EVIDENCE_HASH_MISMATCH:" + path)
    return deepcopy(refs)


def common_evidence_coverage(evidence):
    """Use each source affine/CRS, not the crop bbox or another file's CRS."""
    by_provider = {}
    for item in evidence:
        for provider, source in item["sources"].items():
            if not source.get("native_width_height"):
                raise ValueError("SCOPE_SOURCE_NATIVE_DIMENSIONS_REQUIRED")
            width, height = source["native_width_height"]
            a, b, c, d, e, f = source["source_affine"][:6]
            pixels = []
            for start, end in [((0, 0), (width, 0)), ((width, 0), (width, height)),
                               ((width, height), (0, height)), ((0, height), (0, 0))]:
                pixels.extend([(start[0] + (end[0] - start[0]) * t / 32,
                                start[1] + (end[1] - start[1]) * t / 32) for t in range(32)])
            native = Polygon([(a * x + b * y + c, d * x + e * y + f) for x, y in pixels])
            footprint = transform(Transformer.from_crs(source["raster_crs"], 32629, always_xy=True).transform, native)
            by_provider.setdefault(provider, []).append(footprint)
    if len(by_provider) < 2:
        raise ValueError("TWO_SOURCE_SCOPE_COVERAGE_REQUIRED")
    footprints = [union(items) for items in by_provider.values()]
    common = footprints[0]
    for footprint in footprints[1:]:
        common = common.intersection(footprint)
    return area_only(common)


def apply_scope_patches(request, solver, hash_cache):
    entries = []
    for patch in request.get("scope_patches", []):
        if (patch.get("authorization") != "USER_ACCEPTED_RESEARCH_ASSUMPTION"
                or patch.get("administrative_boundaries_unchanged") is not True):
            raise ValueError("SCOPE_RESEARCH_AUTHORIZATION_REQUIRED")
        if patch.get("coverage_mode") != "COMMON_EVIDENCE_TIFF_AFFINE_FOOTPRINT":
            raise ValueError("ACTUAL_COMMON_SOURCE_COVERAGE_REQUIRED")
        requested = polygon(patch["geometry"])
        evidence = evidence_for(patch, requested, hash_cache)
        coverage = common_evidence_coverage(evidence)
        if requested.difference(coverage).area > 1e-6:
            raise ValueError("SCOPE_PATCH_OUTSIDE_COMMON_SOURCE_COVERAGE")
        admin_refs = checked_refs(patch.get("administrative_boundary_source_refs", []), hash_cache)
        if not admin_refs:
            raise ValueError("IMMUTABLE_ADMINISTRATIVE_BOUNDARY_SOURCE_REQUIRED")
        old = geometry(solver["layers"]["design_scope"])
        new = area_only(old.union(requested).intersection(coverage))
        added, removed = area_only(new.difference(old)), area_only(old.difference(new))
        entry = {"id": patch["id"], "kind": "ROUTING_RESEARCH_SCOPE_EXTENSION_NOT_ADMINISTRATIVE_BOUNDARY", **FLAGS,
                 "rationale": patch["rationale"], "uncertainties": patch["uncertainties"], "evidence": evidence,
                 "requested_world_geometry": mapping(requested), "accepted_world_geometry": mapping(added),
                 "old_research_scope_geometry": mapping(old), "new_research_scope_geometry": mapping(new),
                 "added_research_scope_geometry": mapping(added), "removed_research_scope_geometry": mapping(removed),
                 "old_research_scope_area_m2": old.area, "new_research_scope_area_m2": new.area,
                 "added_research_scope_area_m2": added.area, "removed_research_scope_area_m2": removed.area,
                 "common_actual_tiff_coverage_geometry": mapping(coverage),
                 "administrative_boundary_source_refs": admin_refs, "original_ZNRO_ZPM_unchanged": True,
                 "administrative_boundary_is_not_external_nro_routing_aoi": True,
                 "construction_permission_confirmed": False, "access_permission_confirmed": False}
        original = deepcopy(solver["layers"]["design_scope"][0])
        original["geometry"] = mapping(new)
        original["properties"].update({**FLAGS, "geometry_role": "DESIGN_SCOPE", "research_scope_patch_id": patch["id"],
                                       "source_administrative_boundary_changed": False})
        solver["layers"]["design_scope"] = [original]
        entries.append(entry)
    return entries


def build_shared_registry(spec, solver, public, hash_cache):
    if spec.get("authorization") != "USER_CONFIRMED_SHARED_BOUNDARY_ENTRY":
        raise ValueError("SOURCE_SHARED_BOUNDARY_AUTHORIZATION_REQUIRED")
    maximum = spec.get("maximum_shared_boundary_entries_per_group")
    if type(maximum) is not int or not 0 <= maximum <= 2:
        raise ValueError("MAXIMUM_TWO_SOURCE_SHARED_ENTRIES_PER_GROUP")
    refs = checked_refs(spec.get("source_refs", []), hash_cache)
    if not refs:
        raise ValueError("HASHED_SOURCE_SHARED_GEOMETRY_REQUIRED")
    source = []
    for item in spec["source_buildings"]:
        code = item["properties"]["CODE"]
        geom = transform(Transformer.from_crs(item.get("crs", spec["crs"]), 32629, always_xy=True).transform, polygon(item["geometry"]))
        source.append(feature(code, geom, geometry_role="SOURCE_REVISED_OWNERSHIP_ROOF_REFERENCE_NOT_GROUND_WALL", source_refs=refs))
    roofs = {f["properties"]["CODE"]: shape(f["geometry"]) for f in source}
    if len(roofs) != len(source):
        raise ValueError("DUPLICATE_SOURCE_ROOF_CODE")
    backed = {}
    for ref in refs:
        data = read(ref["path"])
        if isinstance(data, dict) and "groups" in data:
            confirmed = {g["id"]: g["members"] for g in data["groups"]}
            proposed = {g["id"]: g["members"] for g in spec["groups"]}
            if confirmed != proposed:
                raise ValueError("SOURCE_SHARED_GROUP_MEMBERSHIP_MISMATCH")
        if isinstance(data, list):
            features, crs = data, spec["crs"]
        elif "building_faces" in data:
            features = [{"geometry": f["geometry"], "properties": {"CODE": f["imb_code"]}} for f in data["building_faces"]]
            crs = data["crs"]
        else:
            features = data.get("features", data.get("layers", {}).get("buildings", []))
            crs = data.get("crs", spec["crs"])
            if isinstance(crs, dict):
                crs = crs["properties"]["name"]
        for item in features:
            code = item.get("properties", {}).get("CODE")
            if code in roofs:
                geom = transform(Transformer.from_crs(crs, 32629, always_xy=True).transform, polygon(item["geometry"]))
                backed.setdefault(code, []).append(geom)
    if any(not any(geom.symmetric_difference(reference).area < 1e-6 for reference in backed.get(code, [])) for code, geom in roofs.items()):
        raise ValueError("SOURCE_SHARED_ROOF_NOT_SUPPORTED_BY_HASHED_REFERENCE")
    normalized = {code: set_precision(geom, .001) for code, geom in roofs.items()}
    def line_parts(geom):
        if geom.geom_type in {"LineString", "LinearRing"}:
            return [geom] if geom.length >= .3 else []
        return [part for child in getattr(geom, "geoms", ()) for part in line_parts(child)]
    corridors, seen_groups, seen_members = [], set(), set()
    for group in spec["groups"]:
        members = group["members"]
        if group["id"] in seen_groups or len(set(members)) != len(members) or seen_members.intersection(members):
            raise ValueError("DUPLICATE_SOURCE_GROUP_OR_MEMBER")
        if not set(members) <= roofs.keys():
            raise ValueError("SOURCE_GROUP_BUILDING_NOT_FOUND")
        seen_groups.add(group["id"])
        seen_members.update(members)
        for a, b in combinations(members, 2):
            shared = normalized[a].boundary.intersection(normalized[b].boundary)
            for index, line in enumerate(line_parts(shared)):
                code = f"{group['id']}:{a}:{b}:{index}"
                endpoints = [Point(line.coords[0]), Point(line.coords[-1])]
                corridors.append(feature(code, line, id=code, group_id=group["id"], owners=[a, b],
                    authorization="USER_CONFIRMED_SHARED_BOUNDARY_ENTRY", geometry_role="SOURCE_CONFIRMED_SHARED_BOUNDARY_CENTERLINE",
                    shared_wall_geometry=mapping(line), source_refs=refs, width_m=None, centerline_width_m=None,
                    endpoint_extension_m=0.0, endpoint_public_gaps_m=[p.distance(public) for p in endpoints],
                    maximum_entries_per_group=maximum, public_ground_buffer_created=False,
                    automatically_admitted_by_registry=False, not_existing_measured_passage=True,
                    numeric_precision_m=.001, numeric_precision_is_not_engineering_allowance=True,
                    status="SOURCE_AUTHORIZED_CORE_REQUIRES_PUBLIC_ENDPOINT_AND_TRUE_BUILDING_CHECK"))
    solver["layers"]["shared_boundary_corridors"] = corridors
    solver["layers"]["shared_boundary_source_roofs"] = source
    registry = {"groups": deepcopy(spec["groups"]), "maximum_shared_boundary_entries_per_group": maximum,
                "centerline_width_m": None, "source_candidate_count": len(corridors), "source_refs": refs,
                "automatically_admitted_by_registry": False, "source_authorization_is_not_retracted_by_model_envelope": True,
                "source_reference_buildings": source, "source_reference_crs": "EPSG:32629",
                "remaining_gate": "Source core endpoints require admitted public ground and no true building/static/unknown intrusion; no missing-ground lead or width is fabricated."}
    solver["source_authorized_shared_boundary_registry"] = registry
    return registry


def assets_manifest(ledger, refs):
    files = {ref["path"]: deepcopy(ref) for ref in refs}
    for entry in ledger:
        for ref in entry.get("administrative_boundary_source_refs", []):
            files[ref["path"]] = deepcopy(ref)
        for evidence in entry.get("evidence", []):
            for path_key, hash_key, role in [("crop_path", "crop_sha256", "VISUAL_REVIEW_CROP"),
                                            ("crop_index_path", "crop_index_sha256", "CROP_GEOGRAPHIC_INDEX")]:
                files[evidence[path_key]] = {"path": evidence[path_key], "sha256": evidence[hash_key], "role": role}
            for source in evidence["sources"].values():
                files[source["raster_path"]] = {"path": source["raster_path"], "sha256": source["raster_sha256"], "role": "IMMUTABLE_GEOREFERENCED_IMAGERY"}
    return {"schema": "cad2gis.research_review_local_assets.v1", "files": list(files.values()),
            "packaging_note": "Copy these local assets; rewrite request source_refs and crop-index nested paths consistently. Hash content remains unchanged except rewritten JSON indexes, whose digest is recomputed on replay.",
            "final_surface_outputs_are_not_source_evidence": True}


def fixed_registry(admission):
    pbo_owners = {}
    for building in admission["layers"]["buildings"]:
        for code in building["properties"].get("source_pbo_codes", []):
            pbo_owners.setdefault(code, set()).add(building["properties"]["CODE"])
    for item in admission.get("design_surfaces", {}).get("private_fixed_indoor_evidence", []):
        p = item["properties"]
        if p.get("source_layer") == "BOITE" and len(p.get("source_owner_codes", [])) == 1:
            pbo_owners.setdefault(p["source_code"], set()).update(p["source_owner_codes"])
    result = []
    for item in admission["fixed_assets"]:
        attributes = {**item, **item.get("properties", {})}
        code = attributes["CODE"]
        point = transform(Transformer.from_crs(item["crs"], 32629, always_xy=True).transform, shape(item["geometry"]))
        if item["layer"] == "IMB":
            owners = {code}
        elif item["layer"] == "BOITE" and (attributes.get("TYPE") == "PBO" or code.startswith("PBO")):
            owners = pbo_owners.get(code, set())
        else:
            owners = set()
        result.append((code, item["layer"], point, owners))
    return result


def intrusions(owners, registry):
    return {(owner, code) for owner, geom in owners.items() for code, layer, point, source_owners in registry
            if layer in {"IMB", "BOITE"} and source_owners != {owner} and geom.contains(point)}


def unauthorized(owners, registry, exceptions):
    rows = []
    for owner, code in sorted(intrusions(owners, registry)):
        _, _, point, source_owners = next(item for item in registry if item[0] == code)
        if not source_owners:
            continue  # Missing ownership is review evidence, not a fabricated foreign owner.
        depth = point.distance(owners[owner].boundary)
        allowed = any(item.get("authorization") == "USER_CONFIRMED" and item.get("owner") in source_owners
                      and item.get("foreign_building") == owner and item.get("source_pbo_code") == code
                      and depth <= item.get("max_depth_m", -1) and item.get("target")
                      and shape(item["target"]).distance(point) < 1e-6 for item in exceptions)
        if not allowed:
            rows.append({"foreign_building": owner, "source_fixed_code": code,
                         "source_owner_codes": sorted(source_owners), "depth_m": depth})
    return rows


def preview_svg(entry, evidence):
    """Vector-only hypothesis overlay on the unchanged paired review PNG."""
    geom = shape(entry["accepted_world_geometry"])
    bounds = evidence["crop_window_bounds_32629"]
    pixels = affine_transform(geom, [1024 / (bounds[2] - bounds[0]), 0, 0, -1024 / (bounds[3] - bounds[1]),
                                     -bounds[0] * 1024 / (bounds[2] - bounds[0]), bounds[3] * 1024 / (bounds[3] - bounds[1])])
    polygons = [pixels] if pixels.geom_type == "Polygon" else list(getattr(pixels, "geoms", ()))
    paths = []
    for offset in (64, 1152):
        pieces = []
        for poly in polygons:
            if poly.geom_type != "Polygon":
                continue
            for ring in [poly.exterior, *poly.interiors]:
                points = [(x + offset, y + 180) for x, y in ring.coords]
                pieces.append("M " + " L ".join(f"{x:.2f},{y:.2f}" for x, y in points) + " Z")
        paths.append(f'<path d="{" ".join(pieces)}" fill="#ff9400" fill-opacity="0.16" stroke="#e70075" stroke-width="4" fill-rule="evenodd"/>')
    return '<svg viewBox="0 0 2240 1520" aria-label="Proposed research patch" style="position:absolute;inset:0;width:100%;height:100%;pointer-events:none">' + "".join(paths) + '</svg>'


def apply_review(request):
    if request.get("accepted_research_assumptions") is not True:
        raise ValueError("EXPLICIT_RESEARCH_AUTHORIZATION_REQUIRED")
    baseline = Path(request["baseline_directory"]).resolve()
    output = Path(request["output_directory"]).resolve()
    if output == baseline or output.is_relative_to(baseline):
        raise ValueError("RESEARCH_OUTPUT_MUST_NOT_OVERWRITE_BASELINE")
    admission = read(baseline / "admission.json")
    solver = read(baseline / "design-surfaces.json")
    if admission["crs"] != "EPSG:32629" or solver["crs"] != "EPSG:32629":
        raise ValueError("RESEARCH_BASELINE_UTM29_REQUIRED")
    original_policy = deepcopy(solver.get("routing_policy", {}))
    original_roads = deepcopy(solver["layers"]["roads"])
    original_fixed = deepcopy(admission["fixed_assets"])
    registry = fixed_registry(admission)
    owners = {item["properties"]["CODE"]: shape(item["geometry"]) for item in solver["layers"]["buildings"]}
    owner_union_before = union(owners.values())
    old_intrusions = intrusions(owners, registry)
    hash_cache, rejected_owner = {}, []
    supporting_refs = checked_refs(request.get("supporting_assets", []), hash_cache)
    scope_entries = apply_scope_patches(request, solver, hash_cache)
    ledger = list(scope_entries)
    for patch in request.get("owner_patches", []):
        requested = polygon(patch["transfer_geometry"])
        evidence = evidence_for(patch, requested, hash_cache)
        donor, recipient = patch["donor"], patch["recipient"]
        if donor == recipient or donor not in owners or recipient not in owners:
            raise ValueError("TWO_EXISTING_DISTINCT_OWNERS_REQUIRED")
        transfer = area_only(requested.intersection(owners[donor]))
        proposed = dict(owners)
        proposed[donor] = area_only(owners[donor].difference(transfer))
        proposed[recipient] = area_only(owners[recipient].union(transfer))
        new_hits = intrusions(proposed, registry) - intrusions(owners, registry)
        entry = {"id": patch["id"], "kind": "SHARED_OWNERSHIP_BOUNDARY_HYPOTHESIS", **FLAGS,
                 "rationale": patch["rationale"], "uncertainties": patch["uncertainties"],
                 "requested_world_geometry": mapping(requested), "accepted_world_geometry": mapping(transfer),
                 "donor": donor, "recipient": recipient, "evidence": evidence,
                 "old_owner_geometries": {code: mapping(owners[code]) for code in (donor, recipient)},
                 "new_owner_geometries": {code: mapping(proposed[code]) for code in (donor, recipient)},
                 "transfer_area_m2": transfer.area,
                 "construction_parameters": deepcopy(patch.get("construction_parameters", {})),
                 "source_ownership_evidence": deepcopy(patch.get("source_ownership_evidence", [])),
                 "owner_union_delta_area_m2": union(proposed.values()).symmetric_difference(union(owners.values())).area,
                 "new_foreign_fixed_asset_intrusions": sorted(new_hits)}
        if new_hits or proposed[donor].is_empty:
            entry["status"] = "REJECTED_FOREIGN_FIXED_ASSET_INTRUSION"
            rejected_owner.append(patch["id"])
        else:
            if entry["owner_union_delta_area_m2"] > 1e-6:
                raise ValueError("OWNER_PATCH_MUST_PRESERVE_OCCUPIED_UNION")
            owners = proposed
            entry["applied_as_proposed_research"] = True
        ledger.append(entry)
    for item in solver["layers"]["buildings"]:
        code = item["properties"]["CODE"]
        item["geometry"] = mapping(owners[code])
        relevant = [entry["id"] for entry in ledger if code in {entry.get("donor"), entry.get("recipient")}
                    and entry.get("applied_as_proposed_research")]
        if relevant:
            item["properties"].update({**FLAGS, "research_owner_patch_ids": relevant,
                                       "building_kind": "RESEARCH_AVOIDANCE_ENVELOPE"})
    scope = geometry(solver["layers"]["design_scope"])
    obstacles = union([union(owners.values()), geometry(solver["layers"]["obstacles_static"])])
    public_before = geometry(solver["layers"]["routing_surface_candidates"])
    unknown_before = geometry(admission.get("unknown_ground", []))
    additions = []
    for hypothesis in request.get("ground_hypotheses", []):
        requested = polygon(hypothesis["geometry"])
        evidence = evidence_for(hypothesis, requested, hash_cache)
        accepted = area_only(requested.intersection(scope).difference(obstacles))
        samples = [accepted.intersection(shape(line)).length for line in hypothesis.get("width_cross_sections", [])]
        positive = [value for value in samples if value > 1e-6]
        cap = hypothesis.get("width_upper_bound_m")
        if cap is not None and (not samples or max(samples) > cap + 1e-6):
            raise ValueError("GEOMETRIC_WIDTH_EXCEEDS_RESEARCH_CAP")
        entry = {"id": hypothesis["id"], "kind": hypothesis["kind"], **FLAGS,
                 "rationale": hypothesis["rationale"], "uncertainties": hypothesis["uncertainties"],
                 "requested_world_geometry": mapping(requested), "accepted_world_geometry": mapping(accepted),
                 "requested_area_m2": requested.area, "accepted_area_m2": accepted.area,
                 "clipped_by_scope_or_accepted_obstacles_m2": requested.area - accepted.area,
                 "evidence": evidence, "width_upper_bound_m": cap, "width_is_field_measurement": False,
                 "width_cross_sections_world": hypothesis.get("width_cross_sections", []),
                 "geometric_width_samples_m": samples,
                 "geometric_width_interval_m": [min(positive), max(positive)] if positive else [0, 0],
                 "construction_parameters": deepcopy(hypothesis.get("construction_parameters", {}))}
        ledger.append(entry)
        if not accepted.is_empty:
            additions.append(feature(hypothesis["id"], accepted, hypothesis_kind=hypothesis["kind"],
                                     rationale=hypothesis["rationale"], uncertainties=hypothesis["uncertainties"],
                                     evidence=evidence, geometric_width_interval_m=entry["geometric_width_interval_m"],
                                     width_upper_bound_m=cap, source="THIS_SESSION_ASSISTANT_VISUAL_RESEARCH_NOT_MODEL_OUTPUT"))
    added_union = geometry(additions)
    resolved = area_only(unknown_before.intersection(added_union))
    unresolved = area_only(unknown_before.difference(resolved))
    public = area_only(public_before.union(added_union).intersection(scope).difference(obstacles).difference(unresolved))
    partition_error = unknown_before.symmetric_difference(resolved.union(unresolved)).area
    if partition_error > 1e-6 or resolved.intersection(unresolved).area > 1e-6:
        raise ValueError("UNKNOWN_EXACT_PARTITION_FAILED")
    solver["layers"]["routing_surface_candidates"] = [feature("V3_RESEARCH_PUBLIC_GROUND", public,
        origin="BASELINE_PLUS_NAMED_ASSISTANT_RESEARCH_PATCHES",
        hypothesis_ids=[entry["id"] for entry in ledger], public_permission_confirmed=False,
        derivation="BASELINE_UNION_NAMED_VISUAL_RESEARCH_POLYGONS_MINUS_ACCEPTED_BUILDINGS_AND_REMAINING_UNCLASSIFIED")]
    visible = {**FLAGS, "assumptions": ledger, "frontend_notice": "新增面/共同边修订来自本次助手视觉研究；待审查，非人工确认或墙脚测量。"}
    solver["schema"] = "cad2gis.proposed_research_ground_hypotheses.v3"
    solver["research_assumptions"] = visible
    solver["research_patch_status"] = "PROPOSED_REQUIRES_REVIEW"
    solver["parent_unknown_resolution"] = deepcopy(solver.get("unknown_resolution", {}))
    solver["unknown_resolution"] = {
        "policy": "NAMED_ASSISTANT_RESEARCH_POLYGON_INTERSECTIONS_REQUIRES_REVIEW",
        "baseline_directory": str(baseline), "baseline_unclassified_area_m2": unknown_before.area,
        "resolved_by_named_research_hypotheses_area_m2": resolved.area, "unresolved_area_m2": unresolved.area,
        "private_evidence_changes_public_unknown": False, "owner_union_used_to_resolve_unknown": False}
    shared_registry = None
    if request.get("shared_boundary_registry"):
        shared_registry = build_shared_registry(request["shared_boundary_registry"], solver, public, hash_cache)
    admission["layers"] = deepcopy(solver["layers"])
    admission["design_surfaces"] = solver
    admission["unknown_ground"] = [feature("V3_UNRESOLVED_UNCLASSIFIED_GROUND", unresolved,
                                             semantics="UNCLASSIFIED_NOT_FIELD_PROHIBITION")]
    admission["research_assumptions"] = visible
    admission["unknown_resolution"] = deepcopy(solver["unknown_resolution"])
    admission["provenance"] = admission.get("provenance", []) + ledger
    if solver.get("routing_policy", {}) != original_policy or solver["layers"]["roads"] != original_roads or admission["fixed_assets"] != original_fixed:
        raise ValueError("IMMUTABLE_RESEARCH_INPUT_CHANGED")
    final_intrusions = intrusions(owners, registry)
    new_intrusions = final_intrusions - old_intrusions
    if new_intrusions:
        raise ValueError("NEW_FOREIGN_FIXED_ASSET_INTRUSION")
    conflicts = unauthorized(owners, registry, original_policy.get("fixed_entry_endpoint_exceptions", []))
    unassigned_review = [{"overlapping_research_owner": owner, "source_fixed_code": code,
                          "ownership_status": "UNASSIGNED_SOURCE_ASSET_REQUIRES_REVIEW",
                          "depth_m": point.distance(owners[owner].boundary)}
                         for owner, code in sorted(final_intrusions & old_intrusions)
                         for source_code, _, point, source_owners in registry
                         if source_code == code and not source_owners]
    report = {"project_id": request["project_id"], "status": "ADMITTED_RESEARCH",
              **{key: value for key, value in FLAGS.items() if key != "status"},
              "research_patch_status": "PROPOSED_REQUIRES_REVIEW", "hypothesis_ids": [entry["id"] for entry in ledger],
              "rejected_owner_patch_ids": rejected_owner, "remaining_unauthorized_ownership_conflicts": conflicts,
              "preexisting_unassigned_fixed_asset_overlap_review": unassigned_review,
              "new_foreign_fixed_asset_intrusions": sorted(new_intrusions),
              "owner_union_symmetric_difference_area_m2": owner_union_before.symmetric_difference(union(owners.values())).area,
              "baseline_public_area_m2": public_before.area, "public_area_m2": public.area,
              "hypothesis_ground_area_m2": added_union.area, "net_public_area_change_m2": public.area - public_before.area,
              "public_building_intrusion_area_m2": public.intersection(obstacles).area,
              "baseline_unclassified_area_m2": unknown_before.area, "resolved_unknown_area_m2": resolved.area,
              "unresolved_unknown_area_m2": unresolved.area, "unknown_partition_verified": partition_error < 1e-6,
              "private_indoor_evidence_changed": False, "routing_policy_and_roads_unchanged": True,
              "routing_research_scope_added_area_m2": sum(entry["added_research_scope_area_m2"] for entry in scope_entries),
              "routing_research_scope_removed_area_m2": sum(entry["removed_research_scope_area_m2"] for entry in scope_entries),
              "original_ZNRO_ZPM_unchanged": True,
              "source_shared_boundary_core_count": shared_registry["source_candidate_count"] if shared_registry else None,
              "fixed_asset_geometries_unchanged": len(registry), "quantitative_accuracy": None,
              "site_ground_gaps_m": {code: point.distance(public) for code, layer, point, _ in registry if layer == "SITE"},
              "owner_public_gaps_m": {code: geom.distance(public) for code, geom in owners.items()},
              "fresh_graph_executed": False, "optimizer_executed": False}
    output.mkdir(parents=True, exist_ok=True)
    baseline_hashes = {str(baseline / name): digest(baseline / name) for name in ("design-surfaces.json", "admission.json")}
    patch_ledger = {"schema": "cad2gis.proposed_visual_research_patch_ledger.v1", **FLAGS,
                    "baseline_files_sha256": baseline_hashes, "request": request, "patches": ledger,
                    "private_indoor_evidence_authorizes_public_ground": False}
    write(output / "design-surfaces.json", solver)
    write(output / "admission.json", admission)
    write(output / "patch_ledger.json", patch_ledger)
    if scope_entries:
        write(output / "scope_patch_ledger.json", {**scope_entries[-1], "patches": scope_entries})
    if shared_registry:
        write(output / "source_shared_boundary_registry.json", shared_registry)
    write(output / "review_assets_manifest.json", assets_manifest(ledger, supporting_refs + (shared_registry["source_refs"] if shared_registry else [])))
    write(output / "research_patch_summary.json", report)
    write(output / "research_ground_hypotheses.geojson", collection(additions))
    write(output / "resolved_unknown_by_research_hypotheses.geojson", collection([feature("V3_RESEARCH_RESOLVED", resolved)]))
    write(output / "unresolved_unknown_ground.geojson", collection([feature("V3_UNRESOLVED", unresolved)]))
    write(output / "research_owner_boundaries.geojson", collection([
        feature(code, geom, owner_patch_ids=[entry["id"] for entry in ledger if code in {entry.get("donor"), entry.get("recipient")}])
        for code, geom in owners.items() if any(code in {entry.get("donor"), entry.get("recipient")}
                                               and entry.get("applied_as_proposed_research") for entry in ledger)]))
    cards = []
    for entry in ledger:
        images = "".join(f'<div class="pair"><img src="{html.escape(os.path.relpath(item["crop_path"], output).replace(os.sep, "/"))}" loading="lazy">{preview_svg(entry,item)}</div>' for item in entry["evidence"])
        toggle = '<label><input type="checkbox" checked onchange="this.closest(\'section\').querySelectorAll(\'svg\').forEach(x=>x.style.display=this.checked?\'block\':\'none\')"> 显示新增假设：品红边 / 透明橙面（可关闭对照原图）</label>'
        cards.append(f'<section><h2>{html.escape(entry["id"])}</h2><p>{html.escape(entry["rationale"])}</p><p>requires_review=True · HUMAN_REVIEWED=False · field_verified=False</p>{toggle}{images}<pre>{html.escape(json.dumps({k:v for k,v in entry.items() if k!="evidence"},ensure_ascii=False,indent=2))}</pre></section>')
    page = '<!doctype html><meta charset="utf-8"><title>Proposed research assumptions</title><style>body{font:16px system-ui;background:#f5f7f9;color:#152738;max-width:1450px;margin:30px auto}section{background:white;padding:24px;margin:24px 0;border:1px solid #d6dee5}.pair{position:relative}img{width:100%;display:block}pre{white-space:pre-wrap;max-height:400px;overflow:auto}h1{color:#9a2836}</style><h1>助手视觉研究假设：待审查，非实勘</h1><p>原道路几何、道路容差、固定点和0008既有例外均保持；这些假设不是模型原输出，也不是人工核实。</p>' + "".join(cards)
    (output / "review_research_assumptions.html").write_text(page, encoding="utf-8")
    return report


if __name__ == "__main__":
    result = apply_review(read(sys.argv[1]))
    print(json.dumps(result, ensure_ascii=False))

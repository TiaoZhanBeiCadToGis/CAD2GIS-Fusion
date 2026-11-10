"""Build explicitly authorized, conservative research surfaces; never run a solver.

CLI: python prepare_surfaces.py request.json

The default PRIMARY_WITH_INTERPRETED_GROUND_SUPPORT policy combines explicit
latest ground interpretations with the primary imagery road candidates.
Model-negative ground is not classified UNKNOWN. Unreviewed building masks
produce conflict hints rather than overriding explicit ground interpretations.
Uniquely owned primary building candidates can support conservative avoidance
outside those ground references, with OSM outer-edge and hole constraints.
OSM blocks are never filled and centerlines are never buffered. The earlier
STRICT_ALL_ROAD_INTERSECTION policy remains available as an explicit comparison.
Disconnected surfaces and fixed-terminal gaps are reported, never bridged.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from copy import deepcopy
from hashlib import sha256
from itertools import pairwise
from pathlib import Path

from pyproj import CRS, Transformer
from shapely import wkb
from shapely.geometry import (
    GeometryCollection,
    LineString,
    Polygon,
    box,
    mapping,
    shape,
)
from shapely.ops import transform, unary_union

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "project"))
from cad2gis.design.multisource_surface_contract import build_surface_admission
sys.path.insert(0, str(Path(__file__).resolve().parent))
from road_review import classify_legacy_roads, review_road_areas

CRS_OUT = "EPSG:32629"
COMPLEMENT_POLICY = "PRIMARY_WITH_INTERPRETED_GROUND_AND_SECONDARY_COMPLEMENT"
LIMITATIONS = [
    "CONSERVATIVE_RESEARCH_AVOIDANCE_NOT_SURVEYED_GROUND_WALLS",
    "SOURCE_FIXED_ASSETS_ARE_NOT_GEODETIC_CONTROL_AND_ARE_NOT_MOVED",
    "MODEL_SCORES_AND_IMB_COVERAGE_ARE_NOT_POSITIONAL_ACCURACY",
    "BUILDING_LEAN_AND_IMAGE_EPOCH_UNRESOLVED_NO_GLOBAL_TRANSLATION",
    "OSM_CLOSED_BLOCKS_AND_MODEL_NEGATIVES_DO_NOT_DEFINE_SOLID_OR_FREE_GROUND",
    "ACCESS_AND_CONSTRUCTION_PERMISSION_UNCONFIRMED",
    "NO_HEIGHT_ESTIMATED_NO_GRAPH_OR_OPTIMIZER_EXECUTED",
]


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def source_ref(path, provider, **details):
    return {"provider": provider, "path": str(Path(path).resolve()), "sha256": digest(path), **details}


def crs_name(value):
    if isinstance(value, dict):
        value = value.get("properties", {}).get("name")
    if not value:
        raise ValueError("MISSING_GEOMETRY_CRS")
    return CRS.from_user_input(value)


def project(geometry, crs):
    geometry = shape(geometry) if isinstance(geometry, dict) else geometry
    if geometry.is_empty or not geometry.is_valid:
        raise ValueError("INVALID_SOURCE_GEOMETRY")
    parsed = crs_name(crs)
    if parsed != CRS.from_user_input(CRS_OUT):
        geometry = transform(Transformer.from_crs(parsed, CRS_OUT, always_xy=True).transform, geometry)
    return geometry


def union(geometries):
    return unary_union(list(geometries)) if geometries else GeometryCollection()


def areas(geometry):
    if geometry.geom_type in {"Polygon", "MultiPolygon"}:
        return geometry
    return union([areas(part) for part in getattr(geometry, "geoms", ()) if part.area > 0])


def components(geometry):
    if geometry.is_empty:
        return []
    if geometry.geom_type == "Polygon":
        return [geometry]
    return [part for item in getattr(geometry, "geoms", ()) for part in components(item)]


def props(feature):
    return {**{k: deepcopy(v) for k, v in feature.items() if k not in {"type", "geometry", "properties"}},
            **deepcopy(feature.get("properties", {}))}


def feature(code, geometry, refs, **properties):
    return {"type": "Feature", "properties": {
        "CODE": code, "source_refs": deepcopy(refs),
        "geometry_role": "GROUND_SURFACE", "review_status": "ACCEPTED_RESEARCH",
        "ground_reference_status": "INTERPRETED_NOT_SURVEYED", "field_verified": False,
        "ground_wall_verified": False, "height_m": None, "human_reviewed": False,
        "review_basis": "USER_AUTHORIZED_CONSERVATIVE_MULTISOURCE_RESEARCH_POLICY",
        "access_permission_confirmed": False, "construction_permission_confirmed": False,
        **properties,
    }, "geometry": mapping(geometry)}


def geojson(features):
    return {"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": CRS_OUT}}, "features": features}


def load_osm(path, kind):
    path = Path(path)
    if path.suffix.lower() == ".gpkg":
        table = "building_footprints" if kind == "buildings" else "road_centerlines"
        connection = sqlite3.connect("file:" + path.as_posix() + "?mode=ro", uri=True)
        try:
            columns = [row[1] for row in connection.execute(f"PRAGMA table_info({table})")]
            srs = connection.execute("SELECT srs_id FROM gpkg_geometry_columns WHERE table_name=?", (table,)).fetchone()[0]
            rows = connection.execute(f"SELECT * FROM {table}").fetchall()
        finally:
            connection.close()
        features = []
        for row in rows:
            item = dict(zip(columns, row))
            blob = item.pop("geom")
            envelope_bytes = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}[(blob[3] >> 1) & 7]
            geometry = project(wkb.loads(blob[8 + envelope_bytes:]), f"EPSG:{srs}")
            features.append({"type": "Feature", "properties": item, "geometry": mapping(geometry)})
        return features
    data = read(path)
    crs = data.get("crs", "EPSG:4326")  # RFC7946 files lacking a CRS are longitude/latitude.
    return [{"type": "Feature", "properties": props(item),
             "geometry": mapping(project(item["geometry"], item.get("geometry_crs") or crs))}
            for item in data["features"]]


def source_extent(source, metadata):
    image = Path(source["image_path"])
    tif = image if image.suffix.lower() in {".tif", ".tiff"} else image.with_suffix(".tif")
    tif_path = str(tif) if tif.exists() else None
    if "bounds" in metadata and "bounds_crs" in metadata:
        return project(box(*metadata["bounds"]), metadata["bounds_crs"]), tif_path
    if "common_extent_3857" in metadata:
        return project(box(*metadata["common_extent_3857"]), "EPSG:3857"), tif_path
    if "extent_3857" in metadata:
        values = metadata["extent_3857"]
        width = metadata.get("pixel_width", 0) * metadata.get("nominal_projected_pixel_spacing_m", 0)
        height = metadata.get("pixel_height", 0) * metadata.get("nominal_projected_pixel_spacing_m", 0)
        possibilities = [values, [values[0], values[2], values[1], values[3]]]
        compatible = [bounds for bounds in possibilities if width > 0 and height > 0
                      and abs(bounds[2] - bounds[0] - width) < width * 1e-6
                      and abs(bounds[3] - bounds[1] - height) < height * 1e-6]
        if len(compatible) == 1:
            return project(box(*compatible[0]), "EPSG:3857"), tif_path
        raise ValueError("AMBIGUOUS_METADATA_EXTENT_ORDER")
    if tif.exists():
        import rasterio
        with rasterio.open(tif) as dataset:
            if dataset.crs:
                return project(box(*dataset.bounds), dataset.crs), str(tif)
    raise ValueError("EXPLICIT_SOURCE_EXTENT_OR_GEOREFERENCED_TIFF_REQUIRED")


def load_source(source):
    metadata = read(source["image_metadata"])
    actual_sha = digest(source["image_path"])
    metadata_sha = digest(source["image_metadata"])
    extent, tif_path = source_extent(source, metadata)
    output = {"provider": source["provider"], "extent": extent, "building": [], "road": [], "refs": []}
    for kind in ("building", "road"):
        contract_path = source.get(kind + "_contract")
        if not contract_path:
            raise ValueError("BUILDING_AND_ROAD_CONTRACTS_REQUIRED:" + source["provider"])
        contract = read(contract_path)
        if contract.get("source_image_sha256") != actual_sha:
            raise ValueError("SOURCE_IMAGE_HASH_MISMATCH:" + source["provider"])
        if contract.get("source_metadata_sha256") != metadata_sha:
            raise ValueError("SOURCE_METADATA_HASH_MISMATCH:" + source["provider"])
        if tif_path and contract.get("source_geotiff_sha256") and digest(tif_path) != contract["source_geotiff_sha256"]:
            raise ValueError("SOURCE_GEOTIFF_HASH_MISMATCH:" + source["provider"])
        reference = source_ref(
            source["image_path"], source["provider"], analysis_sha256=actual_sha,
            metadata_path=str(Path(source["image_metadata"]).resolve()), metadata_sha256=metadata_sha,
            model_contract_path=str(Path(contract_path).resolve()), model_contract_sha256=digest(contract_path),
            model_sha256=contract.get("model_sha256"), candidate_class=kind.upper(),
            source_acquisition_date=metadata.get("source_acquisition_date", "UNKNOWN"),
        )
        upstream = metadata.get("source_jpeg_sha256")
        if upstream:
            reference["upstream_sha256"] = upstream
        output["refs"].append(reference)
        for item in contract.get("candidates", []):
            geometry = item.get("projected_geometry_epsg3857") or item.get("geometry")
            crs = "EPSG:3857" if item.get("projected_geometry_epsg3857") else contract.get("crs")
            geometry = areas(project(geometry, crs)).intersection(extent)
            if not geometry.is_empty:
                code = item.get("candidate_id") or item.get("properties", {}).get("candidate_id")
                output[kind].append(feature(
                    f"{source['provider']}:{code}", geometry, [{**reference, "source_feature_id": code}],
                    geometry_role="IMAGE_MODEL_CANDIDATE", review_status="UNREVIEWED",
                    ground_reference_status="NOT_GROUND_VERIFIED", source_properties=deepcopy(item.get("properties", {})),
                ))
    return output


def latest_geometry(data):
    crs = data.get("crs")
    buildings, ground, roads, static = {}, [], [], []
    if "building_faces" in data:
        buildings = {item["imb_code"]: project(item["geometry"], crs) for item in data["building_faces"]}
        roads = [project(item, crs) for item in data.get("carriageways", [])]
        ground = roads + [project(item.get("geometry", item), crs) for item in data.get("sidewalks_reference", [])]
        owned_union = union(list(buildings.values()))
        all_roofs = union([project(item.get("geometry", item), crs) for item in data.get("hard_roof_obstacles", [])])
        static = components(areas(all_roofs.difference(owned_union)))
    else:
        layers = data["layers"]
        buildings = {props(item)["CODE"]: project(item["geometry"], crs) for item in layers["buildings"]}
        roads = [project(item["geometry"], crs) for item in layers.get("roads", [])]
        # An aggregate routing candidate can be only scope-minus-roof. Named,
        # explicit ground interpretations provide the face-level evidence.
        ground = roads + [project(item["geometry"], crs) for key in (
            "paved_courtyards", "sidewalks", "sidewalks_reference", "clear_strips", "building_entry_clear_strips")
            for item in layers.get(key, [])]
        static = [project(item["geometry"], crs) for item in layers.get("obstacles_static", [])]
    return buildings, union(ground), union(roads), static


def explicit_unknown(data):
    geometries = []
    for container in (data, data.get("layers", {})):
        for key in ("unknown_ground", "unconfirmed_ground", "unresolved_ground_conflicts"):
            for item in container.get(key, []):
                geometries.append(project(item.get("geometry", item), data["crs"]))
    return union(geometries)


def primary_owner_support(primary, fixed_imbs, roofs, interpreted_ground, osm_buildings,
                          fixed_pbos=None, pbo_owners=None):
    """Only uniquely owned primary components support an owner envelope.

    Shared semantic components are retained as references, never partitioned
    into invented party walls. Positive pixels do not override explicit ground
    or original roof/OSM inner rings. No all-source building union is applied.
    """
    result = {code: [] for code in roofs}
    ambiguous = []
    for item in primary["building"]:
        geometry = shape(item["geometry"])
        owners = [code for code, point in fixed_imbs.items() if geometry.covers(point)]
        if len(owners) != 1:
            ambiguous.append({"candidate_id": item["properties"]["CODE"], "fixed_imb_codes": owners,
                              "reason": "NO_UNIQUE_SOURCE_OWNER_MODEL_COMPONENT_NOT_PARTITIONED"})
            continue
        code = owners[0]
        roof = roofs[code]
        osm_matches = [shape(reference["geometry"]) for reference in osm_buildings
                       if shape(reference["geometry"]).intersects(roof)]
        supported = geometry
        if osm_matches:
            supported = supported.intersection(union(osm_matches))
        holes = [Polygon(ring) for part in components(roof) for ring in part.interiors]
        holes.extend(Polygon(ring) for osm in osm_matches for part in components(osm) for ring in part.interiors)
        other_roofs = union([value for owner, value in roofs.items() if owner != code])
        supported = areas(supported.difference(union([interpreted_ground, other_roofs, *holes])))
        foreign_pbos = foreign_pbo_hits(supported.difference(roof), code, fixed_pbos or {}, pbo_owners or {})
        if foreign_pbos:
            ambiguous.append({"candidate_id": item["properties"]["CODE"],
                              "reason": "PRIMARY_ADDITION_CONFLICTS_WITH_FOREIGN_FIXED_PBO",
                              "owner_code": code, "foreign_pbo_hits": foreign_pbos,
                              "action": "REJECT_ENTIRE_PRIMARY_ADDITION_NO_POINT_EXCEPTION"})
            continue
        if not supported.is_empty:
            result[code].append((item["properties"]["CODE"], supported))
    return result, ambiguous


def foreign_pbo_hits(geometry, owner_code, fixed_pbos, pbo_owners):
    return [{"CODE": code, "source_owner_codes": sorted(pbo_owners.get(code, set())),
             "depth_m": point.distance(geometry.boundary)}
            for code, point in fixed_pbos.items()
            if geometry.covers(point) and pbo_owners.get(code, set()) != {owner_code}]


def guarded_anchor(envelope, point, anchor_code, owner_code, fixed_pbos, pbo_owners, rejections):
    candidate = include_fixed_anchor(envelope, point)
    conflicts = foreign_pbo_hits(candidate.difference(envelope), owner_code, fixed_pbos, pbo_owners)
    if conflicts:
        rejections.append({"anchor_code": anchor_code, "foreign_pbo_hits": conflicts,
                           "reason": "ANCHOR_EXTENSION_CONFLICTS_WITH_FOREIGN_FIXED_PBO",
                           "action": "REJECT_EXTENSION_KEEP_ALL_FIXED_POINTS"})
        return envelope
    return candidate


def private_indoor_evidence(original, building_contract, refs):
    """Bind source indoor carriers through exact CABLE.CODE_INFRA/topology.

    No polygon, corridor width, public access, or new terminal exception is
    inferred. A connected indoor source component requires one building owner
    before its unlisted PBOs can inherit that ownership.
    """
    pbo_owners = {}
    for owner, contract in building_contract.items():
        for code in contract.get("source_pbo_codes", []):
            pbo_owners.setdefault(code, set()).add(owner)
    cables = [item for item in original["layers"].get("CABLE", [])
              if item.get("MODE_POSE") == "COLONNE MONTANTE"]
    adjacency = {}
    for cable in cables:
        start, end = cable.get("ORIGINE"), cable.get("EXTREMITE")
        if start and end:
            adjacency.setdefault(start, set()).add(end)
            adjacency.setdefault(end, set()).add(start)
    visited = set()
    for code in adjacency:
        if code in visited:
            continue
        pending, component = [code], set()
        while pending:
            node = pending.pop()
            if node in component:
                continue
            component.add(node)
            pending.extend(adjacency.get(node, set()) - component)
        visited.update(component)
        owners = set().union(*(pbo_owners.get(node, set()) for node in component))
        if len(owners) == 1:
            for node in component:
                pbo_owners.setdefault(node, set()).update(owners)
    carrier_owners = {}
    for cable in cables:
        owners = pbo_owners.get(cable.get("ORIGINE"), set()) | pbo_owners.get(cable.get("EXTREMITE"), set())
        carrier_owners.setdefault(cable.get("CODE_INFRA"), set()).update(owners)
    result = []
    for layer in ("CABLE", "INFRASTRUCTURE", "BOITE"):
        for item in original["layers"].get(layer, []):
            if layer == "CABLE":
                if item.get("MODE_POSE") != "COLONNE MONTANTE":
                    continue
                owners = pbo_owners.get(item.get("ORIGINE"), set()) | pbo_owners.get(item.get("EXTREMITE"), set())
            elif layer == "INFRASTRUCTURE":
                if item.get("TYPE") != "COLONNE MONTANTE":
                    continue
                owners = carrier_owners.get(item["CODE"], set())
            else:
                if item["CODE"] not in adjacency:
                    continue
                owners = pbo_owners.get(item["CODE"], set())
            result.append(feature(
                "PRIVATE_SOURCE:" + item["CODE"], project(item["geometry"], original["crs"]), refs,
                source_layer=layer, source_code=item["CODE"], original_geometry=deepcopy(item["geometry"]),
                original_crs=original["crs"], source_owner_codes=sorted(owners),
                evidence_role="PRIVATE_FIXED_INDOOR_EVIDENCE", geometry_role="SOURCE_INDOOR_LINE_OR_FIXED_POINT",
                public_ground_authorized=False, source_geometry_moved=False,
                ownership_status="UNIQUE_SOURCE_COMPONENT_OWNER" if len(owners) == 1 else "OWNERSHIP_REVIEW_REQUIRED",
                source_class="COLONNE MONTANTE", ground_reference_status="SOURCE_ENGINEERING_NOT_GROUND_SURVEY",
            ))
    return result, pbo_owners


def road_tags(item):
    attributes = props(item)
    for key in ("tags_json", "osm_tags"):
        if attributes.get(key):
            tags = json.loads(attributes[key]) if isinstance(attributes[key], str) else attributes[key]
            attributes.update(tags)
    return attributes


def secondary_complements(sources, primary_provider, base_ground, osm_roads, scope, refs):
    eligible_osm = [item for item in osm_roads if road_tags(item).get("highway") in {
        "service", "residential", "footway", "path", "pedestrian", "unclassified",
        "primary", "secondary", "tertiary", "track",
    }]
    adopted = []
    for source in sources:
        if source["provider"] == primary_provider:
            continue
        for candidate in source["road"]:
            for index, geometry in enumerate(components(shape(candidate["geometry"]).intersection(scope))):
                matches = [item for item in eligible_osm if geometry.intersects(shape(item["geometry"]))]
                if not matches or not geometry.intersects(base_ground):
                    continue
                addition = areas(geometry.difference(base_ground))
                if addition.is_empty:
                    continue
                adopted.append(feature(
                    f"SECONDARY:{candidate['properties']['CODE']}:{index}", addition,
                    candidate["properties"]["source_refs"] + refs,
                    face_adoption_class="SECONDARY_COMPLEMENT", adopted_provider=source["provider"],
                    source_candidate_id=candidate["properties"]["CODE"], osm_road_references=[road_tags(item) for item in matches],
                    centerline_buffer_used=False, connects_existing_interpreted_or_primary_ground=True,
                    derivation="ACTUAL_SECONDARY_ROAD_MASK_COMPONENT_WITH_OSM_ROAD_SEMANTICS_AND_EXACT_GROUND_CONTACT",
                ))
    return adopted


def include_fixed_anchor(envelope, point):
    """Add an explicitly uncertain ownership wedge; do not alter a source point.

    Connect to the closest exterior edge, preserving original interior rings.
    The added area is avoidance only and is reported separately from roof area.
    """
    if envelope.covers(point):
        return envelope
    if any(Polygon(ring).covers(point) for part in components(envelope) for ring in part.interiors):
        return envelope  # Source ownership conflict does not authorize filling a known courtyard.
    segments = [LineString([start, end]) for part in components(envelope)
                for start, end in zip(list(part.exterior.coords), list(part.exterior.coords)[1:])]
    edge = min(segments, key=lambda segment: segment.distance(point))
    wedge = Polygon([*edge.coords, point.coords[0]])
    if wedge.area == 0:
        # A collinear outside point cannot define a polygonal owner envelope;
        # retain the gap rather than manufacture an arbitrary width.
        return envelope
    return areas(envelope.union(wedge))


def candidate_evidence(geometry, sources, kind):
    output = []
    for source in sources:
        touching = []
        for item in source[kind]:
            candidate = shape(item["geometry"])
            if geometry.intersects(candidate):
                touching.append({"candidate_id": item["properties"]["CODE"],
                                 "intersection_area_m2": geometry.intersection(candidate).area})
        output.append({"provider": source["provider"], "intersecting_candidates": touching,
                       "is_accuracy_measurement": False})
    return output


def prepare(request):
    if request.get("accepted_research_assumptions") is not True:
        raise ValueError("RESEARCH_ASSUMPTIONS_NOT_ACCEPTED")
    if len({source["provider"] for source in request["sources"]}) < 2:
        raise ValueError("TWO_DISTINCT_IMAGERY_SOURCES_REQUIRED")
    old_directory = Path(request["old_input_directory"])
    original_path, building_path = old_directory / "original-records.json", old_directory / "buildings.json"
    old_surface_path = old_directory / "design-surfaces.json"
    original, building_contract, old_surface = read(original_path), read(building_path), read(old_surface_path)
    latest_path = request["latest_interpretation_file"]
    latest_data = read(latest_path)
    latest, interpreted_ground, interpreted_roads, other_roofs = latest_geometry(latest_data)
    fusion_policy = request.get("fusion_policy", "PRIMARY_WITH_INTERPRETED_GROUND_SUPPORT")
    if fusion_policy not in {"PRIMARY_WITH_INTERPRETED_GROUND_SUPPORT", "STRICT_ALL_ROAD_INTERSECTION", COMPLEMENT_POLICY}:
        raise ValueError("UNSUPPORTED_FUSION_POLICY")
    sources = [load_source(source) for source in request["sources"]]
    primary_provider = request.get("primary_provider") or ("Esri" if any(source["provider"] == "Esri" for source in sources) else sources[0]["provider"])
    primary = next((source for source in sources if source["provider"] == primary_provider), None)
    if primary is None:
        raise ValueError("PRIMARY_PROVIDER_NOT_IN_SOURCES")
    imagery_refs = [ref for source in sources for ref in source["refs"]]
    old_ref = source_ref(original_path, "IMMUTABLE_SOURCE_RECORDS")
    latest_ref = source_ref(latest_path, "LATEST_IMAGE_INTERPRETATION")
    ownership_ref = source_ref(building_path, "SOURCE_OWNERSHIP_CONTRACT")
    osm_buildings = load_osm(request["osm_buildings_file"], "buildings")
    osm_roads = load_osm(request["osm_roads_file"], "roads")
    osm_refs = [source_ref(request["osm_buildings_file"], "OpenStreetMap", role="OUTER_REFERENCE_AND_ORIGINAL_HOLES_ONLY"),
                source_ref(request["osm_roads_file"], "OpenStreetMap", role="CENTERLINE_TAG_REFERENCE_NOT_AREA_BOUNDARY")]
    refs = [latest_ref, old_ref, ownership_ref, *imagery_refs, *osm_refs]
    fixed_assets = []
    fixed_by_layer = {}
    for layer in ("IMB", "BOITE", "SITE"):
        fixed_by_layer[layer] = {}
        for item in original["layers"].get(layer, []):
            attributes = props(item)
            point = project(item["geometry"], original["crs"])
            fixed_by_layer[layer][attributes["CODE"]] = point
            fixed_assets.append({"layer": layer, "properties": attributes, "crs": original["crs"],
                                 "geometry": deepcopy(item["geometry"])})
    if set(latest) != set(fixed_by_layer["IMB"]):
        raise ValueError("LATEST_INTERPRETATION_MUST_MATCH_ALL_FIXED_IMB_CODES")
    coverage = sources[0]["extent"]
    for source in sources[1:]:
        coverage = coverage.intersection(source["extent"])
    old_scope = union([project(item["geometry"], old_surface["crs"]) for item in old_surface["layers"]["design_scope"]])
    scope = areas(old_scope.intersection(coverage))
    if scope.is_empty:
        raise ValueError("NO_COMMON_ANALYSIS_SCOPE")
    record = {"schema": "cad2gis.conservative_multisource_research.v1", "project_id": request["project_id"],
              "crs": CRS_OUT, "limitations": LIMITATIONS, "accepted_research_assumptions": True,
              "fusion_policy": fusion_policy, "primary_provider": primary_provider,
              "layers": {key: [] for key in ("design_scope", "building_ownership_envelopes", "building_ground_research",
                                               "roads_ground_research", "routing_surface_candidates", "courtyard_voids", "unknown_ground")}}
    record["layers"]["design_scope"] = [feature("COMMON_RESEARCH_SCOPE", scope, refs, geometry_role="DESIGN_SCOPE")]
    changed = []
    old_buildings = {props(item)["CODE"]: project(item["geometry"], old_surface["crs"])
                     for item in old_surface["layers"].get("buildings", [])}
    boundary_segments, owner_reviews = [], []
    private_evidence, pbo_owners = private_indoor_evidence(original, building_contract, [old_ref, ownership_ref])
    fixed_pbos = {props(item)["CODE"]: fixed_by_layer["BOITE"][props(item)["CODE"]]
                  for item in original["layers"].get("BOITE", [])
                  if props(item).get("TYPE") == "PBO" or props(item)["CODE"].startswith("PBO")}
    primary_support, ambiguous_primary = primary_owner_support(
        primary, fixed_by_layer["IMB"], latest, interpreted_ground, osm_buildings, fixed_pbos, pbo_owners)
    primary_reference_faces = []
    for code, roof in latest.items():
        contract = building_contract.get(code, {})
        owner_point = fixed_by_layer["IMB"][code]
        supported_parts = primary_support[code] if fusion_policy != "STRICT_ALL_ROAD_INTERSECTION" else []
        primary_additions = areas(union([geometry for _, geometry in supported_parts]).difference(roof))
        rejected_anchor_extensions = []
        envelope = guarded_anchor(areas(union([roof, primary_additions])), owner_point, code,
                                  code, fixed_pbos, pbo_owners, rejected_anchor_extensions)
        if not primary_additions.is_empty:
            primary_reference_faces.append(feature(
                code + ":PRIMARY_SUPPORTED_ADDITION", primary_additions, refs,
                geometry_role="PRIMARY_SUPPORTED_RESEARCH_AVOIDANCE_ADDITION", primary_provider=primary_provider,
                adopted_primary_candidate_ids=[candidate_id for candidate_id, _ in supported_parts],
                ground_reference_status="UNCERTAIN_RESEARCH_ENVELOPE", owner_code=code,
            ))
        pbo_codes = contract.get("source_pbo_codes", [])
        source_pbos = []
        missing_pbos = []
        for pbo_code in pbo_codes:
            point = fixed_by_layer["BOITE"].get(pbo_code)
            if point is None:
                missing_pbos.append(pbo_code)
                continue
            source_pbos.append({"CODE": pbo_code, "geometry": mapping(point), "geometry_moved": False})
            envelope = guarded_anchor(envelope, point, pbo_code, code, fixed_pbos, pbo_owners, rejected_anchor_extensions)
        osm_matches = [props(item).get("osm_id", props(item).get("CODE")) for item in osm_buildings
                       if shape(item["geometry"]).intersects(envelope)]
        evidence = candidate_evidence(envelope, sources, "building")
        source_cables = [{"CODE": item.get("CODE"), "geometry": deepcopy(item["geometry"]),
                          "crs": original["crs"], "geometry_moved": False}
                         for item in original["layers"].get("CABLE", [])
                         if item.get("ORIGINE") in pbo_codes or item.get("EXTREMITE") in pbo_codes]
        owned = feature(
            code, envelope, refs, geometry_role="CONSERVATIVE_RESEARCH_AVOIDANCE_ENVELOPE",
            authorization="USER_ACCEPTED_RESEARCH_ASSUMPTION",
            ground_uncertainty="Latest roof and original terminal positions are conservative avoidance references; ground-wall displacement and image epoch remain unmeasured.",
            reason="Preserve revised per-building ownership and avoid source-referenced roof extent while subtracting both imagery models' external building conflicts from public ground.",
            source_building_contract=deepcopy(contract), source_pbo_codes=pbo_codes, source_pbos=source_pbos,
            source_owned_terminal_cables=source_cables, source_point_moved=False,
            latest_roof_reference_geometry=mapping(roof), ownership_extension_area_m2=envelope.difference(roof).area,
            primary_provider=primary_provider, adopted_primary_candidate_ids=[candidate_id for candidate_id, _ in supported_parts],
            primary_supported_addition_area_m2=primary_additions.area,
            primary_supported_addition_geometry=mapping(primary_additions),
            primary_model_over_explicit_ground_is_conflict_hint_only=True,
            rejected_anchor_extensions=rejected_anchor_extensions,
            multisource_building_evidence=evidence, osm_outer_reference_ids=osm_matches,
            OSM_closed_envelope_used_as_solid=False, ground_wall_verified=False,
        )
        record["layers"]["building_ownership_envelopes"].append(owned)
        if code not in old_buildings or roof.symmetric_difference(old_buildings[code]).area > 1e-6:
            changed.append(code)
        for part_index, part in enumerate(components(envelope)):
            for ring_index, ring in enumerate([part.exterior, *part.interiors]):
                coordinates = list(ring.coords)
                for edge_index, (start, end) in enumerate(pairwise(coordinates)):
                    boundary_segments.append(feature(
                        f"{code}:{part_index}:{ring_index}:{edge_index}", LineString([start, end]), refs,
                        geometry_role="RESEARCH_AVOIDANCE_EDGE_NOT_GROUND_WALL", owner_code=code,
                        source_model_evidence=evidence, osm_outer_reference_ids=osm_matches,
                        interior_ring=ring_index > 0, edge_position_accuracy=None,
                    ))
        owner_reviews.append({"CODE": code, "missing_source_pbos": missing_pbos,
                              "ownership_extension_area_m2": envelope.difference(roof).area,
                              "primary_supported_addition_area_m2": primary_additions.area,
                              "primary_provider": primary_provider,
                              "source_base_foreign_pbo_hits": foreign_pbo_hits(roof, code, fixed_pbos, pbo_owners),
                              "rejected_anchor_extensions": rejected_anchor_extensions,
                              "model_evidence": evidence, "osm_outer_reference_ids": osm_matches,
                              "fixed_imb_covered": envelope.covers(owner_point), "ground_wall_verified": False})
    for index, roof in enumerate(other_roofs):
        record["layers"]["building_ground_research"].append(feature(
            f"OTHER_RESEARCH_AVOIDANCE:{index}", roof, refs,
            geometry_role="CONSERVATIVE_RESEARCH_AVOIDANCE_ENVELOPE",
            authorization="USER_ACCEPTED_RESEARCH_ASSUMPTION", ground_uncertainty="Other image-visible roof; ground wall unmeasured.",
            reason="Conservative avoidance of a non-service image-interpreted structure.",
        ))
    owner_union = union([shape(item["geometry"]) for item in record["layers"]["building_ownership_envelopes"]])
    avoidance_union = union([owner_union, *other_roofs])
    road_unions = [union([shape(item["geometry"]) for item in source["road"]]) for source in sources]
    road_agreement = road_unions[0]
    for geometry in road_unions[1:]:
        road_agreement = road_agreement.intersection(geometry)
    primary_roads = union([shape(item["geometry"]) for item in primary["road"]])
    secondary_faces = []
    if fusion_policy == "STRICT_ALL_ROAD_INTERSECTION":
        supported_ground = areas(interpreted_ground.intersection(road_agreement).intersection(scope))
    else:
        supported_ground = areas(union([interpreted_ground, primary_roads]).intersection(scope))
        if fusion_policy == COMPLEMENT_POLICY:
            secondary_faces = secondary_complements(sources, primary_provider, supported_ground, osm_roads, scope, osm_refs)
            supported_ground = areas(union([supported_ground, *[shape(item["geometry"]) for item in secondary_faces]]))
    model_buildings = union([shape(item["geometry"]) for source in sources for item in source["building"]])
    external_model_conflict = areas(model_buildings.intersection(scope).difference(avoidance_union))
    original_unknown = areas(explicit_unknown(latest_data).intersection(scope))
    resolved_unknown = GeometryCollection()
    if fusion_policy == "STRICT_ALL_ROAD_INTERSECTION":
        unknown = areas(scope.difference(union([supported_ground, avoidance_union])).union(external_model_conflict))
    else:
        if request.get("unknown_resolution_policy") == "DIRECT_NEW_POSITIVE_EVIDENCE":
            if fusion_policy != COMPLEMENT_POLICY:
                raise ValueError("UNKNOWN_RECLASSIFICATION_REQUIRES_EXPLICIT_COMPLEMENT_POLICY")
            resolved_unknown = areas(original_unknown.intersection(supported_ground).difference(avoidance_union))
        unknown = areas(original_unknown.difference(resolved_unknown))
    record["private_fixed_indoor_evidence"] = private_evidence
    record["unknown_resolution"] = {
        "policy": request.get("unknown_resolution_policy", "PRESERVE_EXPLICIT_UNKNOWN"),
        "original_source_file": str(Path(latest_path).resolve()), "original_source_file_sha256": digest(latest_path),
        "original_mask_union_wkb_sha256": sha256(original_unknown.wkb).hexdigest(),
        "original_area_m2": original_unknown.area, "resolved_public_ground_area_m2": resolved_unknown.area,
        "unresolved_area_m2": unknown.area, "private_evidence_changes_public_unknown": False,
        "owner_union_used_to_resolve_unknown": False,
    }
    for index, geometry in enumerate(components(unknown)):
        record["layers"]["unknown_ground"].append(feature(
            f"UNKNOWN:{index}", geometry, refs, review_status="UNRESOLVED",
            geometry_role="UNKNOWN_GROUND_EXCLUSION", ground_reference_status="UNCONFIRMED",
            reason=("Explicit unclassified/unresolved ground after only direct new positive-evidence reclassification. Private source indoor evidence does not authorize public ground."
                    if fusion_policy != "STRICT_ALL_ROAD_INTERSECTION" else
                    "Strict comparison only: outside latest interpreted and all-model-supported ground, or external model building conflict."),
        ))
    if not supported_ground.is_empty:
        supported_osm = [props(item) for item in osm_roads if shape(item["geometry"]).intersects(supported_ground)]
        record["layers"]["routing_surface_candidates"] = [feature(
            "MULTISOURCE_RESEARCH_GROUND", supported_ground, refs,
            derivation=("EXPLICIT_INTERPRETED_GROUND_UNION_PRIMARY_ROAD_CANDIDATES_MINUS_EXPLICIT_EXCLUSIONS_AT_ADMISSION"
                        if fusion_policy != "STRICT_ALL_ROAD_INTERSECTION" else
                        "LATEST_INTERPRETED_GROUND_INTERSECT_ALL_IMAGERY_ROAD_CANDIDATES_MINUS_EXCLUSIONS_AT_ADMISSION"),
            primary_provider=primary_provider, fusion_policy=fusion_policy,
            interpreted_ground_area_m2=interpreted_ground.intersection(scope).area,
            primary_road_candidate_area_m2=union([shape(item["geometry"]) for item in primary["road"]]).intersection(scope).area,
            source_road_evidence=candidate_evidence(supported_ground, sources, "road"),
            osm_road_references=supported_osm, centerline_buffer_used=False,
            ground_uncertainty="Semantic image support is a conservative research assumption, not ground survey or access permission.",
        )]
        if fusion_policy == COMPLEMENT_POLICY:
            parts = []
            interpreted = areas(interpreted_ground.intersection(scope))
            if not interpreted.is_empty:
                parts.append(feature("INTERPRETED_EXPLICIT_GROUND", interpreted, refs,
                                     face_adoption_class="INTERPRETED", centerline_buffer_used=False,
                                     ground_uncertainty="Explicit image ground interpretation; not field surveyed."))
            primary_part = areas(primary_roads.intersection(scope).difference(interpreted))
            if not primary_part.is_empty:
                parts.append(feature("PRIMARY_ROAD_RESEARCH_CANDIDATES", primary_part, refs,
                                     face_adoption_class="PRIMARY", adopted_provider=primary_provider,
                                     centerline_buffer_used=False, ground_uncertainty="Primary semantic road evidence; not field surveyed."))
            parts.extend(secondary_faces)
            record["layers"]["routing_surface_candidates"] = parts
    road_result = review_road_areas(
        legacy_geometry=areas(supported_ground.intersection(interpreted_roads)),
        legacy_classification=classify_legacy_roads(latest_data),
        primary_candidates=primary["road"], osm_roads=osm_roads, scope=scope,
        exclusions=union([avoidance_union, unknown]), refs=refs,
        review=request.get("road_review"))
    record["layers"]["roads_ground_research"] = road_result["roads"]
    record["road_review"] = deepcopy(road_result["report"])
    admission = build_surface_admission(record, project_id=request["project_id"], fixed_assets=fixed_assets,
                                        accepted_research_assumptions=True)
    admission["road_review"] = deepcopy(road_result["report"])
    if road_result["non_carriageway_access_corridors"]:
        admission["layers"]["non_carriageway_access_corridors"] = deepcopy(road_result["non_carriageway_access_corridors"])
    solver = {"crs": CRS_OUT, "schema": "cad2gis.multisource_research_solver_surfaces.v1",
              "layers": admission["layers"], "routing_policy": deepcopy(old_surface.get("routing_policy", {})),
              "research_limitations": LIMITATIONS, "surface_admission_status": admission["status"]}
    solver["private_fixed_indoor_evidence"] = deepcopy(private_evidence)
    solver["unknown_resolution"] = deepcopy(record["unknown_resolution"])
    solver["road_review"] = deepcopy(road_result["report"])
    # These tolerances are inherited policies, never positional accuracy claims.
    solver["routing_policy"].update(public_trunks_inside_roof_allowed=False, fixed_assets_moved=False,
                                    source_owned_terminal_entry_only=True, ground_wall_verified=False)
    admission["design_surfaces"] = solver
    admitted_surface = union([shape(item["geometry"]) for item in admission["layers"]["routing_surface_candidates"]])
    for review, owned in zip(owner_reviews, record["layers"]["building_ownership_envelopes"]):
        geometry = shape(owned["geometry"])
        review["public_surface_gap_m"] = geometry.distance(admitted_surface) if not admitted_surface.is_empty else None
        review["needs_entry_review"] = (review["public_surface_gap_m"] is None or review["public_surface_gap_m"] > 1e-6
                                          or bool(review["missing_source_pbos"]))
    existing_exceptions = old_surface.get("routing_policy", {}).get("fixed_entry_endpoint_exceptions", [])
    unresolved_owner_conflicts = []
    for review in owner_reviews:
        for hit in review["source_base_foreign_pbo_hits"]:
            # Audit existing authorization only; never create or widen one.
            point = fixed_pbos[hit["CODE"]]
            hit["covered_by_existing_user_authorization"] = any(
                exception.get("owner") in hit["source_owner_codes"]
                and exception.get("foreign_building") == review["CODE"]
                and exception.get("source_pbo_code") == hit["CODE"]
                and exception.get("authorization") == "USER_CONFIRMED"
                and hit["depth_m"] <= exception.get("max_depth_m", -1)
                and exception.get("target") and shape(exception["target"]).distance(point) < 1e-6
                for exception in existing_exceptions)
            if not hit["covered_by_existing_user_authorization"]:
                unresolved_owner_conflicts.append({"foreign_building": review["CODE"], **hit})
    output = Path(request["output_directory"])
    output.mkdir(parents=True, exist_ok=True)
    differences = []
    for kind in ("building", "road"):
        geometries = [union([shape(item["geometry"]) for item in source[kind]]) for source in sources]
        agreement = geometries[0]
        for geometry in geometries[1:]:
            agreement = agreement.intersection(geometry)
        disagreement = areas(union(geometries).difference(agreement).intersection(scope))
        if not disagreement.is_empty:
            differences.append(feature(kind.upper() + "_SOURCE_DISAGREEMENT", disagreement, refs,
                                       geometry_role="SOURCE_CONFLICT_NOT_GROUND_TRUTH", review_status="UNRESOLVED"))
    summary = {"status": admission["status"], "project_id": request["project_id"], "extent_32629": list(scope.bounds),
               "output_directory": str(output.resolve()), "network_generated": False, "optimizer_executed": False,
               "route_replay_allowed": False, "quantitative_accuracy": None, "fixed_assets_moved": False,
               "surface_area_m2": admitted_surface.area, "unknown_ground_area_m2": unknown.area,
               "original_unknown_ground_area_m2": original_unknown.area,
               "resolved_unknown_ground_area_m2": resolved_unknown.area,
               "secondary_complement_area_m2": union([shape(item["geometry"]) for item in secondary_faces]).area,
               "private_fixed_indoor_evidence_count": len(private_evidence),
               "private_evidence_resolves_public_unknown": False,
               "road_review_status": road_result["report"]["status"],
               "new_reviewed_road_area_m2": road_result["report"]["new_reviewed_road_area_m2"],
               "pending_osm_road_ids": road_result["report"]["pending_osm_road_ids"],
               "surface_connected_components": len(components(admitted_surface)),
               "requires_entry_review": [item["CODE"] for item in owner_reviews if item["needs_entry_review"]],
               "changed_buildings_vs_old_input": changed, "source_count": len(sources),
               "fusion_policy": fusion_policy, "primary_provider": primary_provider,
               "model_negative_ground_classified_unknown": fusion_policy == "STRICT_ALL_ROAD_INTERSECTION",
               "unreviewed_building_masks_override_explicit_ground": False,
               "primary_candidates_without_unique_ownership": ambiguous_primary,
               "source_base_ownership_conflicts": [review for review in owner_reviews if review["source_base_foreign_pbo_hits"]],
               "ownership_hard_rule_preflight_status": ("BLOCKED_SOURCE_OWNERSHIP_CONFLICT" if unresolved_owner_conflicts else "NO_UNAUTHORIZED_BASE_OWNERSHIP_CONFLICT_FOUND"),
               "unresolved_base_ownership_conflicts": unresolved_owner_conflicts,
               "limitations": LIMITATIONS}
    record["source_manifest"] = {"request": deepcopy(request), "source_refs": refs}
    write(output / "record.json", record)
    write(output / "admission.json", admission)
    write(output / "design-surfaces.json", solver)
    write(output / "road_review.json", road_result["report"])
    if road_result["non_carriageway_access_corridors"]:
        write(output / "non_carriageway_access_corridors.geojson", geojson(road_result["non_carriageway_access_corridors"]))
    write(output / "difference_summary.json", {"changed_buildings_vs_old_input": changed, "changed_count": len(changed),
                                                "latest_interpretation_sha256": digest(latest_path), "owner_reviews": owner_reviews})
    write(output / "preparation_summary.json", summary)
    for name, values in [("boundary_segments", boundary_segments), ("source_disagreement", differences),
                         ("unknown_ground", record["layers"]["unknown_ground"]),
                         ("original_unknown_ground", [feature("ORIGINAL_UNCLASSIFIED_MASK", original_unknown, [latest_ref], geometry_role="ORIGINAL_UNCLASSIFIED_MASK_NOT_FIELD_PROHIBITION")]),
                         ("resolved_unknown_ground", [feature("DIRECT_POSITIVE_EVIDENCE_RESOLVED", resolved_unknown, refs, geometry_role="DIRECT_NEW_POSITIVE_GROUND_INTERSECTION")]),
                         ("private_fixed_indoor_evidence", private_evidence),
                         ("secondary_complement_faces", secondary_faces),
                         ("osm_buildings_reference", osm_buildings), ("osm_roads_reference", osm_roads),
                         ("primary_adopted_avoidance_faces", primary_reference_faces),
                         ("interpreted_ground_reference", [feature("LATEST_EXPLICIT_GROUND", interpreted_ground, [latest_ref], geometry_role="EXPLICIT_INTERPRETED_GROUND_REFERENCE")]),
                         ("model_building_ground_conflicts", [feature("UNREVIEWED_MODEL_CONFLICT_HINT", external_model_conflict.intersection(supported_ground), refs, geometry_role="MODEL_CONFLICT_HINT_NOT_EXCLUSION", review_status="UNREVIEWED")]),
                         ("research_ownership_envelopes", record["layers"]["building_ownership_envelopes"])]:
        write(output / (name + ".geojson"), geojson(values))
    for source in sources:
        for kind in ("building", "road"):
            write(output / f"{source['provider']}_{kind}_model_reference.geojson", geojson(source[kind]))
    return summary


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python prepare_surfaces.py request.json")
    result = prepare(read(sys.argv[1]))
    # JSON escapes keep Chinese workspace paths safe on Windows cp1252 pipes.
    print(json.dumps(result, ensure_ascii=True))
    raise SystemExit(0 if result["status"] == "ADMITTED_RESEARCH" else 2)

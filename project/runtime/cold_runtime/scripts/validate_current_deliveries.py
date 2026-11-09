# -*- coding: utf-8 -*-
"""Validate the two current country deliveries after topology repair."""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from pathlib import Path
import sys

import geopandas as gpd
import pandas as pd
from shapely import wkt
from shapely.geometry import LineString, Point
from shapely.ops import unary_union

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cad2gis.qgis_value_domains import validate_qgis_value_maps

ROOT = PROJECT_ROOT / "data" / "output" / "final"
CONTRACT_PATH = PROJECT_ROOT / "config" / "delivery_regression_contract.json"
LAYERS = ("SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO")


def geometry_tolerance(crs, geometry, metres: float = 0.001) -> float:
    """Return a small engineering tolerance in the current CRS units."""

    if crs is None or not crs.is_geographic:
        return metres
    point = geometry.representative_point()
    latitude = max(-89.999999, min(89.999999, float(point.y)))
    radians = math.radians(latitude)
    metres_per_degree_latitude = (
        111_132.92
        - 559.82 * math.cos(2.0 * radians)
        + 1.175 * math.cos(4.0 * radians)
    )
    metres_per_degree_longitude = max(
        1.0,
        111_412.84 * math.cos(radians) - 93.5 * math.cos(3.0 * radians),
    )
    return metres / min(metres_per_degree_latitude, metres_per_degree_longitude)


def package(
    name: str, qgz_name: str, *, root: Path = ROOT,
) -> tuple[Path, Path]:
    base = root / name
    shape = base / "Shape"
    missing = [
        str(shape / f"{layer}{extension}")
        for layer in LAYERS
        for extension in (".shp", ".shx", ".dbf", ".prj", ".cpg", ".qml", ".qmd")
        if not (shape / f"{layer}{extension}").is_file()
    ]
    if not (shape / qgz_name).is_file():
        missing.append(str(shape / qgz_name))
    if missing:
        raise AssertionError("Incomplete package: " + ", ".join(missing))
    gpkg = next((base / "gpkg").glob("*.gpkg"))
    return shape, gpkg


def read_optional_layer(gpkg: Path, layer_name: str) -> gpd.GeoDataFrame:
    """Read a review layer, returning an empty frame when no findings exist."""

    available = set(gpd.list_layers(gpkg)["name"].astype(str))
    if layer_name not in available:
        return gpd.GeoDataFrame()
    return gpd.read_file(gpkg, layer=layer_name)


def validate_delivery_contract(country: str, gpkg: Path, contract: dict) -> dict:
    """Lock the current verified package against upstream-policy regressions."""

    expected = contract["countries"][country]
    counts = {}
    crs_values = set()
    for layer_name in contract["layers"]:
        frame = gpd.read_file(gpkg, layer=layer_name)
        counts[layer_name] = len(frame)
        crs_values.add(str(frame.crs))
    if counts != expected["layer_counts"]:
        raise AssertionError(
            f"{country} layer counts changed: expected={expected['layer_counts']}, "
            f"actual={counts}"
        )
    total = sum(counts.values())
    if total != expected["total_features"]:
        raise AssertionError(
            f"{country} total feature count changed: "
            f"expected={expected['total_features']}, actual={total}"
        )
    if crs_values != {expected["crs"]}:
        raise AssertionError(
            f"{country} CRS contract changed: expected={expected['crs']}, "
            f"actual={sorted(crs_values)}"
        )
    return {"total_features": total, "layer_counts": counts, "crs": expected["crs"]}


def validate_model_walk_junctions(cable, ptech, site, cases):
    """Source-specific acceptance anchors; never used by the conversion engine."""
    cable, ptech, site = (frame.to_crs(3857) for frame in (cable, ptech, site))
    result = []
    for case in cases:
        matches = cable[cable["EXTREMITE"].eq(case["downstream"])]
        assert len(matches) == 1, f"Missing/duplicate cable to {case['downstream']}"
        row = matches.iloc[0]
        assert row["ORIGINE"] == case["upstream"], "Return cable incorrectly re-rooted"
        assert row["ASSEMBLY_RULE_ID"] == "SOURCE_WALK_DEVICE_PATH_V3"
        assert json.loads(row["SOURCE_CABLE_HANDLES"]) == [case["source_handle"]]
        pole = ptech[ptech["CODE"].eq(case["via_ptech"])].iloc[0].geometry
        root = site[site["CODE"].eq(case["excluded_site"])].iloc[0].geometry
        original = wkt.loads(row["ORIGINAL_ROUTE_WKT"])
        start, end = int(row["SOURCE_WALK_VERTEX_START"]), int(row["SOURCE_WALK_VERTEX_END"])
        coords = list(original.coords)[min(start, end):max(start, end) + 1]
        if start > end:
            coords.reverse()
        raw = LineString(coords)
        assert len(coords) == len(row.geometry.coords)
        assert row.geometry.equals_exact(raw, .001), "Original parallel trace was collapsed"
        assert abs(row.geometry.distance(pole) - raw.distance(pole)) < .001
        assert row.geometry.distance(root) > 1, "Spurious return to FDT"
        indices = json.loads(row["SOURCE_WALK_VERTEX_INDICES"])
        assert indices == sorted(set(indices)) or indices == sorted(set(indices), reverse=True)
        result.append({**case, "source_order_verified": True,
                       "source_vertex_slice_exact": True, "no_return_to_site": True,
                       "junction_offset_m": row.geometry.distance(pole),
                       "distance_to_site_m": row.geometry.distance(root)})
    return result


def validate_shared_field_convergence_frames(
    country: str,
    cable: pd.DataFrame,
    infrastructure: pd.DataFrame,
) -> dict[str, int]:
    """Require the country-neutral post-finalizer field contract."""
    required_cable = {
        "CAPACITE", "MODULO", "TUBE_COUNT", "STATUT", "TYPE_PROP",
    }
    required_infrastructure = {"CODE", "NOM", "LONGUEUR", "TYPE_LOG"}
    missing = sorted(required_cable - set(cable.columns))
    if missing:
        raise AssertionError(f"{country} CABLE missing convergence fields: {missing}")
    missing = sorted(required_infrastructure - set(infrastructure.columns))
    if missing:
        raise AssertionError(
            f"{country} INFRASTRUCTURE missing convergence fields: {missing}"
        )

    capacity = pd.to_numeric(cable["CAPACITE"], errors="coerce")
    module = pd.to_numeric(cable["MODULO"], errors="coerce")
    tubes = pd.to_numeric(cable["TUBE_COUNT"], errors="coerce")
    material_ok = (
        capacity.gt(0)
        & module.gt(0)
        & (capacity % module).eq(0)
        & tubes.eq(capacity / module)
    )
    if not material_ok.all():
        raise AssertionError(
            f"{country} CABLE MODULO/TUBE_COUNT convergence is incomplete"
        )

    planned = cable["STATUT"].fillna("").astype(str).str.upper().eq("EN PROJET")
    construction = cable["TYPE_PROP"].fillna("").astype(str).str.upper().eq(
        "CONSTRUCTION"
    )
    if not construction[planned].all():
        raise AssertionError(f"{country} planned CABLE TYPE_PROP is incomplete")

    infra_complete = (
        infrastructure["CODE"].fillna("").astype(str).str.strip().ne("")
        & infrastructure["NOM"].fillna("").astype(str).str.strip().ne("")
        & pd.to_numeric(infrastructure["LONGUEUR"], errors="coerce").gt(0)
        & infrastructure["TYPE_LOG"].fillna("").astype(str).str.strip().ne("")
    )
    if not infra_complete.all():
        raise AssertionError(
            f"{country} INFRASTRUCTURE NOM/LONGUEUR/TYPE_LOG convergence is incomplete"
        )
    return {
        "optical_material_complete": int(material_ok.sum()),
        "planned_property_complete": int(construction[planned].sum()),
        "infrastructure_identity_length_role_complete": int(infra_complete.sum()),
    }


def validate_zone_reference_frames(
    frames: dict[str, gpd.GeoDataFrame], expected: dict,
) -> dict:
    """Require service-zone identity to reach every layer that owns a reference."""

    zpm = frames["ZPM"]
    znro = frames["ZNRO"]
    if len(zpm) != int(expected.get("zpm_count", len(zpm))):
        raise AssertionError(f"ZPM count changed: {len(zpm)}")
    if len(znro) != int(expected.get("znro_count", len(znro))):
        raise AssertionError(f"ZNRO count changed: {len(znro)}")

    required = {
        "SITE": ("REF_PLAQUE", "REF_NRO"),
        "BOITE": ("REF_PLAQUE", "REF_NRO", "REF_PM"),
        "CABLE": ("REF_PLAQUE", "REF_NRO", "REF_PM"),
        "IMB": ("REF_PLAQUE",),
        "PTECH": ("REF_PLAQUE",),
        "INFRASTRUCTURE": ("REF_PLAQUE",),
        "ZPM": ("REF_PLAQUE", "REF_NRO", "REF_SRO"),
        "ZNRO": ("REF_PLAQUE", "REF_NRO"),
    }
    for layer, fields in required.items():
        frame = frames[layer]
        for field in fields:
            if field not in frame.columns:
                raise AssertionError(f"{layer} missing field {field}")
            values = frame[field].fillna("").astype(str).str.strip()
            if values.eq("").any():
                raise AssertionError(f"{layer} has empty {field}")

    zpm_codes = set(zpm["CODE"].fillna("").astype(str).str.strip()) - {""}
    site_codes = set(
        frames["SITE"]["CODE"].fillna("").astype(str).str.strip()
    ) - {""}
    zpm_roots = set(zpm["REF_SRO"].fillna("").astype(str).str.strip()) - {""}
    if expected.get("zpm_one_per_fdt"):
        if zpm_codes != site_codes or zpm_roots != site_codes:
            raise AssertionError(
                "ZPM CODE/REF_SRO does not form one service zone per SITE root: "
                f"zpm={sorted(zpm_codes)}, roots={sorted(zpm_roots)}, "
                f"sites={sorted(site_codes)}"
            )
    for layer in ("BOITE", "CABLE"):
        refs = set(
            frames[layer]["REF_PM"].fillna("").astype(str).str.strip()
        ) - {""}
        if not refs.issubset(site_codes & zpm_codes):
            raise AssertionError(
                f"{layer} REF_PM references unknown service roots: "
                f"{sorted(refs - (site_codes & zpm_codes))}"
            )

    plaques = set(zpm["REF_PLAQUE"].astype(str).str.strip())
    nros = set(zpm["REF_NRO"].astype(str).str.strip())
    for layer, fields in required.items():
        frame = frames[layer]
        if "REF_PLAQUE" in fields:
            values = set(frame["REF_PLAQUE"].fillna("").astype(str).str.strip()) - {""}
            if not values.issubset(plaques):
                raise AssertionError(f"{layer} REF_PLAQUE is inconsistent with ZPM")
        if "REF_NRO" in fields:
            values = set(frame["REF_NRO"].fillna("").astype(str).str.strip()) - {""}
            if not values.issubset(nros):
                raise AssertionError(f"{layer} REF_NRO is inconsistent with ZPM")

    expected_counts = expected.get("zpm_service_counts") or {}
    if expected_counts:
        actual_counts = {
            str(row["CODE"]): int(row.get("NB_PRISES") or 0)
            for _, row in zpm.iterrows()
        }
        if actual_counts != expected_counts:
            raise AssertionError(
                f"ZPM service counts changed: expected={expected_counts}, actual={actual_counts}"
            )

    if expected.get("zpm_partition_covers_znro"):
        zone_union = unary_union(list(zpm.geometry))
        nro_union = unary_union(list(znro.geometry))
        tolerance = max(1e-18, float(nro_union.area) * 1e-9)
        if zone_union.symmetric_difference(nro_union).area > tolerance:
            raise AssertionError("ZPM partition no longer covers the ZNRO geometry")
        overlap = 0.0
        for left in range(len(zpm)):
            for right in range(left + 1, len(zpm)):
                overlap += zpm.geometry.iloc[left].intersection(
                    zpm.geometry.iloc[right]
                ).area
        if overlap > tolerance:
            raise AssertionError("ZPM service zones overlap")

    return {
        "zpm_codes": sorted(zpm_codes),
        "site_codes": sorted(site_codes),
        "all_reference_fields_complete": True,
    }


def validate_indonesia_cable_frames(
    cable: pd.DataFrame,
    infrastructure: pd.DataFrame,
    site: pd.DataFrame,
    boite: pd.DataFrame,
    imb: pd.DataFrame,
    expected: dict,
) -> dict:
    """Validate formal optical CABLE and physical Sling Wire separation."""

    non_optical_types = {"SLING_WIRE", "DROP_DUCT", "FEEDER_CABLE_ROUTE"}
    cable_types = cable["TYPE_CABLE"].fillna("").astype(str).str.upper()
    if cable_types.isin(non_optical_types).any():
        raise AssertionError("Indonesia formal CABLE still contains non-optical assets")
    if len(cable) != expected["formal_optical_cable_count"]:
        raise AssertionError(
            f"Indonesia formal optical CABLE count changed: {len(cable)}"
        )

    roles = {
        str(role): int(count)
        for role, count in cable_types.value_counts().sort_index().items()
    }
    if roles != expected["formal_cable_role_counts"]:
        raise AssertionError(
            f"Indonesia formal CABLE roles changed: expected="
            f"{expected['formal_cable_role_counts']}, actual={roles}"
        )
    required_fields = ("CODE", "NOM", "ORIGINE", "EXTREMITE", "TYPE_CABLE", "REF_PM")
    for field in required_fields:
        values = cable[field].fillna("").astype(str).str.strip()
        if values.eq("").any():
            raise AssertionError(f"Indonesia formal CABLE has empty {field}")
    codes = cable["CODE"].fillna("").astype(str).str.strip()
    if codes.duplicated().any() or not codes.str.match(r"^(CTR|CDI|CDR)-IDN-GOR-").all():
        raise AssertionError("Indonesia formal CABLE CODE is not unique/stable")
    if not cable["NOM"].fillna("").astype(str).str.strip().eq(codes).all():
        raise AssertionError("Indonesia source-unnamed CABLE NOM is not CODE fallback")
    if cable["CAPACITE"].isna().any():
        raise AssertionError("Indonesia formal optical CABLE lost source capacity")
    used = pd.to_numeric(cable["NB_FIBRE_UTIL"], errors="coerce")
    available = pd.to_numeric(cable["NB_FIBRE_DISP"], errors="coerce")
    capacity = pd.to_numeric(cable["CAPACITE"], errors="coerce")
    if used.isna().any() or not used.eq(0).all():
        raise AssertionError("Indonesia planned CABLE used fibres are not audited zero defaults")
    if available.isna().any() or not available.eq(capacity).all():
        raise AssertionError("Indonesia planned CABLE available fibres do not equal capacity")

    site_codes = set(site["CODE"].fillna("").astype(str).str.strip()) - {""}
    pm_refs = set(cable["REF_PM"].fillna("").astype(str).str.strip()) - {""}
    if not pm_refs.issubset(site_codes):
        raise AssertionError(
            f"Indonesia CABLE REF_PM does not reference SITE: {sorted(pm_refs - site_codes)}"
        )
    endpoint_codes = set()
    for frame in (site, boite, imb):
        endpoint_codes.update(frame["CODE"].fillna("").astype(str).str.strip())
    endpoint_codes.discard("")
    for field in ("ORIGINE", "EXTREMITE"):
        values = set(cable[field].fillna("").astype(str).str.strip()) - {""}
        if not values.issubset(endpoint_codes):
            raise AssertionError(
                f"Indonesia CABLE {field} references unknown assets: "
                f"{sorted(values - endpoint_codes)}"
            )
    source_handles = cable["SOURCE_CABLE_HANDLES"].fillna("").astype(str)
    if source_handles.str.contains(r"(?i)4B64|4B65|4B67", regex=True).any():
        raise AssertionError("Indonesia formal CABLE contains legend sample handles")

    sling = infrastructure[
        infrastructure["SOURCE_SUBTYPE"].fillna("").astype(str).str.upper().eq(
            "SLING_WIRE"
        )
    ]
    if len(sling) != expected["sling_wire_infrastructure_count"]:
        raise AssertionError(f"Indonesia Sling Wire count changed: {len(sling)}")
    if not sling["TYPE"].fillna("").astype(str).str.upper().eq("AERIEN").all():
        raise AssertionError("Indonesia Sling Wire is not AERIEN infrastructure")
    if not sling["TOPOLOGY_ROLE"].fillna("").astype(str).str.upper().eq(
        "PHYSICAL_SUPPORT"
    ).all():
        raise AssertionError("Indonesia Sling Wire lost physical-support semantics")
    infra_codes = infrastructure["CODE"].fillna("").astype(str).str.strip()
    infra_names = infrastructure["NOM"].fillna("").astype(str).str.strip()
    if infra_codes.eq("").any() or infra_codes.duplicated().any():
        raise AssertionError("Indonesia INFRASTRUCTURE CODE is empty or duplicated")
    if not infra_codes.str.match(r"^INF-IDN-GOR-\d{6}$").all():
        raise AssertionError("Indonesia INFRASTRUCTURE CODE does not follow stable project format")
    if not infra_names.eq(infra_codes).all():
        raise AssertionError("Indonesia source-unnamed INFRASTRUCTURE NOM is not CODE fallback")

    return {
        "formal_optical_cable": len(cable),
        "formal_cable_roles": roles,
        "sling_wire_infrastructure": len(sling),
        "ref_pm": sorted(pm_refs),
    }


def validate_indonesia_infrastructure_frames(
    infrastructure: gpd.GeoDataFrame,
    ptech: gpd.GeoDataFrame,
    cable: gpd.GeoDataFrame,
    expected: dict,
) -> dict:
    """Require exact PTECH endpoints and continuous derived-carrier coverage."""

    status = infrastructure["SEMANTIC_STATUS"].fillna("").astype(str).str.upper()
    derived = infrastructure[status.isin({
        "DERIVED_FROM_CABLE", "DERIVED_CONFIRMED_ENCASEMENT",
    })].copy()
    if len(derived) != expected["derived_infrastructure_count"]:
        raise AssertionError(
            "Indonesia derived INFRASTRUCTURE count changed: "
            f"expected={expected['derived_infrastructure_count']}, actual={len(derived)}"
        )

    ptech_by_code = {
        str(row.get("CODE") or "").strip(): row.geometry
        for _, row in ptech.iterrows()
        if str(row.get("CODE") or "").strip()
    }
    exact_both = 0
    detached: list[str] = []
    for _, row in infrastructure.iterrows():
        geometry = row.geometry
        if geometry is None or geometry.is_empty or geometry.geom_type != "LineString":
            detached.append(str(row.get("CODE") or "<uncoded>"))
            continue
        tolerance = geometry_tolerance(infrastructure.crs, geometry)
        endpoints = (Point(geometry.coords[0]), Point(geometry.coords[-1]))
        references = (
            str(row.get("ORIGINE") or "").strip(),
            str(row.get("EXTREMITE") or "").strip(),
        )
        matches = [
            bool(reference)
            and reference in ptech_by_code
            and endpoint.distance(ptech_by_code[reference]) <= tolerance
            for endpoint, reference in zip(endpoints, references)
        ]
        if all(matches):
            exact_both += 1
        else:
            detached.append(str(row.get("CODE") or "<uncoded>"))
    if detached or exact_both != expected["infrastructure_both_ptech_endpoints"]:
        raise AssertionError(
            "Indonesia INFRASTRUCTURE endpoint is not an exact PTECH relation: "
            + ", ".join(detached)
        )

    if infrastructure.crs is not None and infrastructure.crs.is_geographic:
        derived_metric = derived.to_crs(3857)
        cable_metric = cable.to_crs(3857)
    else:
        derived_metric = derived
        cable_metric = cable
    carrier_union = unary_union(derived_metric.geometry.tolist())
    coverage_tolerance = 0.001
    uncovered_metres = [
        float(geometry.difference(carrier_union.buffer(coverage_tolerance)).length)
        for geometry in cable_metric.geometry
    ]
    covered = sum(length <= coverage_tolerance for length in uncovered_metres)
    if covered != expected["formal_cable_covered_by_derived_infrastructure"]:
        raise AssertionError(
            "Indonesia formal CABLE is not continuously covered by derived INF: "
            f"covered={covered}/{len(cable)}, max_uncovered_m="
            f"{max(uncovered_metres, default=0.0)}"
        )

    return {
        "total": len(infrastructure),
        "derived": len(derived),
        "both_ptech_endpoints": exact_both,
        "formal_cable_covered": covered,
        "max_uncovered_cable_length_m": max(uncovered_metres, default=0.0),
    }


def _source_cable_handles(row: pd.Series) -> set[str]:
    """Collect source route handles from formal and quarantined cable rows."""

    handles: set[str] = set()
    for field in ("SOURCE_CABLE_HANDLES", "SOURCE_ROUTE_HANDLE", "HANDLE"):
        raw = row.get(field)
        if raw is None or (not isinstance(raw, (list, tuple, set)) and pd.isna(raw)):
            continue
        if isinstance(raw, (list, tuple, set)):
            values = raw
        else:
            text = str(raw).strip()
            if not text:
                continue
            try:
                decoded = json.loads(text)
                # Bare hexadecimal CAD handles such as 100713E2 are valid
                # JSON numbers too; never coerce their source identity.
                values = decoded if isinstance(decoded, list) else [text]
            except (TypeError, ValueError, json.JSONDecodeError):
                values = text.replace(";", ",").split(",")
        handles.update(
            str(value).strip().strip("[]\"'")
            for value in values
            if str(value).strip().strip("[]\"'")
        )
    return handles


def validate_fdt_source_ports(
    site: pd.Series, linked_cables: pd.DataFrame, expected: dict,
) -> dict:
    """Verify source identities independently of collapsed business geometry.

    One source route may produce multiple formal links and several source
    identities may share a coordinate. Neither is evidence loss. All checks
    here use source-CRS audit fields, never delivered/reprojected endpoints.
    """
    def decode(value):
        try:
            return json.loads(value) if isinstance(value, str) else value
        except (TypeError, ValueError) as exc:
            raise AssertionError('FDT source evidence is not valid JSON') from exc

    def coordinate(values):
        if (not isinstance(values, (list, tuple)) or len(values) != 2
                or any(isinstance(v, bool) or not isinstance(v, (int, float))
                       or not math.isfinite(v) for v in values)):
            raise AssertionError('FDT source coordinates are missing or nonfinite')
        return tuple(float(v) for v in values)

    ports = decode(site.get('SITE_SOURCE_PORTS'))
    if not isinstance(ports, list) or not ports:
        raise AssertionError('FDT source endpoint identity evidence is missing')
    identities = {}
    for port in ports:
        if not isinstance(port, dict):
            raise AssertionError('FDT source port must be an object')
        handle, endpoint = port.get('cable_handle'), port.get('endpoint')
        if not isinstance(handle, str) or not handle.strip() or endpoint not in ('START', 'END'):
            raise AssertionError('FDT source HANDLE/endpoint identity is invalid')
        key = (handle, endpoint)
        if key in identities:
            raise AssertionError('FDT source endpoint identity is duplicated')
        identities[key] = coordinate([port.get('x'), port.get('y')])
    declared_count = site.get('SITE_SOURCE_PORT_COUNT')
    if isinstance(declared_count, bool) or declared_count != len(identities):
        raise AssertionError('FDT source endpoint count does not match evidence')
    if {f'{h}:{e}' for h, e in identities} != set(expected['source_endpoint_identities']):
        raise AssertionError('FDT source endpoint identities differ from frozen contract')
    try:
        geometry = wkt.loads(site.get('SITE_SOURCE_PORTS_WKT') or '')
        points = list(geometry.geoms) if geometry.geom_type == 'MultiPoint' else [geometry]
        if any(p.geom_type != 'Point' or p.is_empty for p in points):
            raise ValueError('not source points')
        coordinates = [coordinate([p.x, p.y]) for p in points]
    except Exception as exc:
        raise AssertionError('FDT source port WKT evidence is missing or invalid') from exc
    if Counter(coordinates) != Counter(identities.values()):
        raise AssertionError('FDT source port WKT disagrees with identity evidence')
    if len(set(coordinates)) != expected['unique_source_coordinates']:
        raise AssertionError('FDT unique source coordinate count changed')
    if len(linked_cables) != expected['linked_cables']:
        raise AssertionError('FDT source contract formal connection count changed')
    matched = set()
    for _, cable in linked_cables.iterrows():
        handles = _source_cable_handles(cable)
        endpoint = cable.get('SOURCE_SITE_PORT_END')
        xy = coordinate(decode(cable.get('SOURCE_SITE_PORT')))
        matches = {key for key, value in identities.items()
                   if key[0] in handles and key[1] == endpoint and value == xy}
        if not matches:
            raise AssertionError('FDT linked CABLE lacks matching source endpoint evidence')
        matched.update(matches)
    if matched != set(identities):
        raise AssertionError('FDT source endpoint has no linked CABLE provenance')
    return {
        'source_endpoint_identities': len(identities),
        'unique_source_coordinates': len(set(coordinates)),
        'linked_cables': len(linked_cables),
    }


def validate_indonesia_fat_cable_evidence(
    boite: pd.DataFrame,
    cable: pd.DataFrame,
    assembly_review: pd.DataFrame,
    delivery_review: pd.DataFrame,
    expected: dict,
) -> dict:
    """Require every FAT to meet its source-recorded optical route exactly.

    A route can legitimately remain in either cable review layer.  Those
    geometries are evidence quarantine, so excluding them would incorrectly
    report the C branches as detached merely because they are not yet formal
    business CABLE records.
    """

    fats = boite[
        boite["TYPE"].fillna("").astype(str).str.upper().eq("FAT")
    ]
    if len(fats) != expected["fat_count"]:
        raise AssertionError(f"Indonesia FAT source count changed: {len(fats)}")

    route_geometries: dict[str, list] = {}
    for frame in (cable, assembly_review, delivery_review):
        for _, route in frame.iterrows():
            geometry = route.get("geometry")
            if geometry is None or geometry.is_empty:
                continue
            for handle in _source_cable_handles(route):
                route_geometries.setdefault(handle, []).append(geometry)

    detached: list[str] = []
    exact = 0
    for _, fat in fats.iterrows():
        code = str(fat.get("CODE") or "").strip()
        handle = str(fat.get("CONNECTED_CABLE_HANDLE") or "").strip()
        matches = route_geometries.get(handle, [])
        if not handle or not matches:
            detached.append(f"{code or '<uncoded>'}:{handle or '<missing-handle>'}")
            continue
        distance = min(fat.geometry.distance(geometry) for geometry in matches)
        if distance > 1e-8:
            detached.append(f"{code or '<uncoded>'}:{handle}:distance={distance}")
            continue
        exact += 1
    if detached or exact != expected["fat_recorded_cable_exact"]:
        raise AssertionError(
            "Indonesia FAT is detached from its recorded optical cable: "
            + ", ".join(detached)
        )

    formal_endpoint_exact = 0
    if "fat_formal_cable_endpoint_exact" in expected:
        required_endpoint_fields = {"ORIGINE", "EXTREMITE"}
        missing_endpoint_fields = required_endpoint_fields - set(cable.columns)
        if missing_endpoint_fields:
            raise AssertionError(
                "Indonesia formal CABLE endpoint fields missing: "
                + ", ".join(sorted(missing_endpoint_fields))
            )

        detached_formal: list[str] = []
        for _, fat in fats.iterrows():
            code = str(fat.get("CODE") or "").strip()
            linked = cable[
                cable["ORIGINE"].fillna("").astype(str).eq(code)
                | cable["EXTREMITE"].fillna("").astype(str).eq(code)
            ]
            endpoint_distances = []
            for _, route in linked.iterrows():
                coordinates = list(route.geometry.coords)
                if str(route.get("ORIGINE") or "").strip() == code:
                    endpoint_distances.append(
                        fat.geometry.distance(Point(coordinates[0]))
                    )
                if str(route.get("EXTREMITE") or "").strip() == code:
                    endpoint_distances.append(
                        fat.geometry.distance(Point(coordinates[-1]))
                    )
            if not endpoint_distances or min(endpoint_distances) > 1e-8:
                detached_formal.append(code or "<uncoded>")
            else:
                formal_endpoint_exact += 1
        if (
            detached_formal
            or formal_endpoint_exact != expected["fat_formal_cable_endpoint_exact"]
        ):
            raise AssertionError(
                "Indonesia FAT is missing from formal CABLE endpoints: "
                + ", ".join(detached_formal)
            )

    moved = fats[
        fats["MOUNT_CABLE_STATUS"].fillna("").astype(str).eq(
            "EVIDENCED_TAIL_COLOCATED"
        )
    ]
    if len(moved) != expected["optical_tail_colocated"]:
        raise AssertionError(
            "Indonesia evidenced optical-tail repair count changed: "
            f"{len(moved)}"
        )
    if not moved["MOUNT_CABLE_EVIDENCE"].fillna("").astype(str).eq(
        "CONNECTED_CABLE_HANDLE_AND_UNIQUE_ENDPOINT"
    ).all():
        raise AssertionError("Indonesia optical-tail repair lost source evidence")

    route_nodes = fats[
        fats["MOUNT_CABLE_STATUS"].fillna("").astype(str).eq(
            "EVIDENCED_ROUTE_NODE_COLOCATED"
        )
    ]
    if len(route_nodes) != expected.get("optical_route_node_colocated", 0):
        raise AssertionError(
            "Indonesia evidenced route-node repair count changed: "
            f"{len(route_nodes)}"
        )
    if not route_nodes["MOUNT_CABLE_EVIDENCE"].fillna("").astype(str).eq(
        "CONNECTED_CABLE_HANDLE_AND_EXACT_ROUTE_NODE"
    ).all():
        raise AssertionError("Indonesia route-node repair lost source evidence")

    result = {
        "fat_recorded_cable_exact": exact,
        "optical_tail_colocated": len(moved),
        "optical_route_node_colocated": len(route_nodes),
    }
    if "fat_formal_cable_endpoint_exact" in expected:
        result["fat_formal_cable_endpoint_exact"] = formal_endpoint_exact
    if "optical_route_node_colocated" not in expected:
        result.pop("optical_route_node_colocated")
    return result


def validate_indonesia_homepass(gpkg: Path, expected: dict) -> dict:
    """Validate the source Home Number → service area → formal FAT contract."""

    imbs = gpd.read_file(gpkg, layer="IMB")
    boites = gpd.read_file(gpkg, layer="BOITE")
    required = {
        "CODE", "BPE_CODE", "SOURCE_HANDLE", "SOURCE_LAYER",
        "SOURCE_PREMISE_LABEL", "SERVICE_AREA_SOURCE_HANDLE",
        "SERVICE_BOITE_SOURCE_HANDLE", "SERVICE_RELATION_STATUS",
        "AREA_BOITE_MATCHING_EVIDENCE", "PREMISE_GEOMETRY_EVIDENCE",
    }
    missing = required - set(imbs.columns)
    if missing:
        raise AssertionError(
            "Indonesia Homepass evidence fields missing: " + ", ".join(sorted(missing))
        )
    if len(imbs) != expected["homepass_count"]:
        raise AssertionError(
            f"Indonesia Homepass count changed: {len(imbs)}"
        )

    labels = imbs["SOURCE_PREMISE_LABEL"].fillna("").astype(str).str.strip()
    numeric_mask = labels.str.fullmatch(r"\d+")
    named_mask = ~numeric_mask
    codes = imbs["CODE"].fillna("").astype(str).str.strip()
    bpe_codes = imbs["BPE_CODE"].fillna("").astype(str).str.strip()
    source_handles = imbs["SOURCE_HANDLE"].fillna("").astype(str).str.strip()
    area_handles = (
        imbs["SERVICE_AREA_SOURCE_HANDLE"].fillna("").astype(str).str.strip()
    )
    boite_handles = (
        imbs["SERVICE_BOITE_SOURCE_HANDLE"].fillna("").astype(str).str.strip()
    )

    if int(numeric_mask.sum()) != expected["homepass_numeric_count"]:
        raise AssertionError("Indonesia numeric Homepass count changed")
    if int(named_mask.sum()) != expected["homepass_named_count"]:
        raise AssertionError("Indonesia named Homepass count changed")
    if set(labels[named_mask]) != set(expected["homepass_named_labels"]):
        raise AssertionError("Indonesia named premise source labels changed")
    if codes[numeric_mask].eq("").any() or not codes[numeric_mask].str.fullmatch(
        r"IDN-GOR-BAT-\d{9}"
    ).all():
        raise AssertionError("Indonesia numeric Homepass formal CODE is incomplete")
    if codes[named_mask].ne("").any():
        raise AssertionError("Indonesia named premise received an invented formal CODE")
    if int(codes.ne("").sum()) != expected["homepass_formal_code_count"]:
        raise AssertionError("Indonesia Homepass formal CODE count changed")
    if source_handles.eq("").any() or source_handles.nunique() != len(imbs):
        raise AssertionError("Indonesia Homepass source handles are not one-to-one")
    if area_handles.eq("").any() or area_handles.nunique() != expected[
        "homepass_service_area_count"
    ]:
        raise AssertionError("Indonesia Homepass service-area assignment is incomplete")
    if boite_handles.eq("").any() or boite_handles.nunique() != expected[
        "homepass_service_boite_count"
    ]:
        raise AssertionError("Indonesia Homepass FAT assignment is incomplete")
    if not imbs["SERVICE_RELATION_STATUS"].fillna("").eq("UNIQUE_CANDIDATE").all():
        raise AssertionError("Indonesia Homepass contains a pending service relation")
    if not imbs["AREA_BOITE_MATCHING_EVIDENCE"].fillna("").eq(
        "UNIQUE_COMPLETE_AREA_BOITE_MATCHING"
    ).all():
        raise AssertionError("Indonesia area/FAT relation is not globally unique")
    if not imbs["PREMISE_GEOMETRY_EVIDENCE"].fillna("").eq(
        "SOURCE_HOME_NUMBER_TEXT_ANCHOR"
    ).all():
        raise AssertionError("Indonesia IMB geometry is not source-text anchored")

    fats = boites[boites["TYPE"].fillna("").str.upper().eq("FAT")]
    formal_fat_codes = set(fats["CODE"].fillna("").astype(str).str.strip()) - {""}
    if bpe_codes.eq("").any() or len(bpe_codes) != expected["homepass_bpe_code_count"]:
        raise AssertionError("Indonesia Homepass BPE_CODE backfill is incomplete")
    if not set(bpe_codes).issubset(formal_fat_codes):
        raise AssertionError("Indonesia Homepass references a non-formal FAT CODE")
    if set(boite_handles) != set(fats["HANDLE"].fillna("").astype(str).str.strip()):
        raise AssertionError("Indonesia Homepass source-handle relation lost a FAT")

    return {
        "homepasses": len(imbs),
        "numeric_formal_codes": int(codes[numeric_mask].ne("").sum()),
        "named_without_invented_code": int(codes[named_mask].eq("").sum()),
        "service_areas": int(area_handles.nunique()),
        "service_boites": int(boite_handles.nunique()),
        "bpe_codes": int(bpe_codes.ne("").sum()),
    }


def main(candidate_root: Path | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    delivery_root = Path(candidate_root) if candidate_root is not None else ROOT
    contract = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
    if contract.get("schema_version") != 1:
        raise AssertionError("Unsupported delivery regression contract schema")
    mshape, morocco = package(
        "Morocco", "AGA_Morocco.qgz", root=delivery_root,
    )
    ishape, indonesia = package(
        "Indonesia", "Gorontalo_Indonesia.qgz", root=delivery_root,
    )
    qgis_value_domains = {
        "Morocco": validate_qgis_value_maps(
            PROJECT_ROOT, "morocco", mshape, "AGA_Morocco.qgz"
        ),
        "Indonesia": validate_qgis_value_maps(
            PROJECT_ROOT, "indonesia", ishape, "Gorontalo_Indonesia.qgz"
        ),
    }
    contract_result = {
        "Indonesia": validate_delivery_contract("Indonesia", indonesia, contract),
        "Morocco": validate_delivery_contract("Morocco", morocco, contract),
    }

    def validate_fdts(country: str, gpkg: Path, shape_dir: Path):
        boite_frame = gpd.read_file(gpkg, layer="BOITE")
        site_frame = gpd.read_file(gpkg, layer="SITE")
        cable_frame = gpd.read_file(gpkg, layer="CABLE")
        records = []
        boite_fdts = boite_frame[
            boite_frame["TYPE"].fillna("").str.upper().eq("FDT")
        ].copy()
        if not boite_fdts.empty:
            raise AssertionError(f"{country}: FDT must not remain in BOITE")
        type_mask = site_frame["TYPE"].fillna("").str.upper().eq("FDT")
        equipment_mask = (
            site_frame["EQUIPMENT_TYPE"].fillna("").str.upper().eq("FDT")
            if "EQUIPMENT_TYPE" in site_frame.columns
            else pd.Series(False, index=site_frame.index)
        )
        site_fdt_mask = type_mask | equipment_mask
        site_fdts = site_frame[site_fdt_mask].copy()
        site_fdts["_delivery_layer"] = "SITE"
        expected_fdt_count = contract["countries"][country]["invariants"].get("fdt_count")
        if expected_fdt_count is not None and len(site_fdts) != expected_fdt_count:
            raise AssertionError(
                f"{country}: expected {expected_fdt_count} FDT SITE records, got {len(site_fdts)}"
            )
        fdts = site_fdts.reset_index(drop=True)
        for _, fdt_row in fdts.iterrows():
            delivery_layer = "SITE"
            delivered = gpd.read_file(shape_dir / "SITE.shp")
            code_value = str(fdt_row.get("CODE") or "").strip()
            handle_value = str(fdt_row.get("HANDLE") or "").strip()
            node_ref = code_value or str(fdt_row.get("TOPOLOGY_NODE_REF") or "").strip()
            if not node_ref:
                node_ref = code_value or (f"HANDLE:{handle_value}" if handle_value else "")
            if not node_ref:
                raise AssertionError(f"{country}: FDT has no source-derived topology reference")
            linked_frame = cable_frame[
                (cable_frame["ORIGINE"] == node_ref) | (cable_frame["EXTREMITE"] == node_ref)
            ]
            if code_value:
                marker = delivered[delivered["CODE"] == code_value]
            else:
                # The portable Morocco-template Shapefile intentionally omits
                # provenance HANDLE.  Select the uncoded delivered FDT by its
                # source footprint centre; the richer GPKG remains the source
                # of topology references and evidence fields.
                fdt_markers = delivered[
                    delivered["TYPE"].fillna("").str.upper().eq("FDT")
                ]
                if fdt_markers.empty:
                    marker = fdt_markers
                else:
                    centre = fdt_row.geometry.centroid
                    nearest_index = min(
                        fdt_markers.index,
                        key=lambda index: fdt_markers.at[index, "geometry"].distance(centre),
                    )
                    marker = fdt_markers.loc[[nearest_index]]
            if len(marker) != 1 or linked_frame.empty:
                raise AssertionError(
                    f"{country} {node_ref}: missing marker or linked CABLE"
                )
            point = marker.geometry.iloc[0]
            linked_endpoint_distances = []
            for _, cable_row in linked_frame.iterrows():
                endpoints = [Point(cable_row.geometry.coords[0]), Point(cable_row.geometry.coords[-1])]
                linked_endpoint_distances.append(min(endpoint.distance(point) for endpoint in endpoints))
            if any(distance > 1e-8 for distance in linked_endpoint_distances):
                raise AssertionError(
                    f"{country} {node_ref}: linked optical CABLE does not meet SITE point"
                )
            footprint_wkt = str(fdt_row.get("SOURCE_FOOTPRINT_WKT") or "")
            if not footprint_wkt:
                raise AssertionError(f"{country} {node_ref}: source footprint evidence is missing")
            footprint = wkt.loads(footprint_wkt)
            if point.geom_type != "Point" or footprint.geom_type != "Polygon":
                raise AssertionError(f"{country} {node_ref}: invalid point/footprint evidence")
            source_contract = contract['countries'][country]['invariants']['fdt_source_evidence']
            if node_ref not in source_contract:
                raise AssertionError(f'{country}: FDT source contract missing for {node_ref}')
            source_ports = validate_fdt_source_ports(fdt_row, linked_frame, source_contract[node_ref])
            records.append({
                "code": code_value or None,
                "topology_node_ref": node_ref,
                "linked_cables": len(linked_frame),
                **source_ports,
                "business_layer": delivery_layer,
                # SOURCE_FOOTPRINT_WKT deliberately stays in source CAD CRS,
                # while delivery geometry is reprojected.  It is parseable
                # audit/contact evidence, not rendered business geometry.
                "source_footprint_evidence": True,
                "business_geometry": point.geom_type,
            })
        return boite_frame, records

    boite, morocco_fdts = validate_fdts("Morocco", morocco, mshape)
    _iboite, indonesia_fdts = validate_fdts("Indonesia", indonesia, ishape)
    indonesia_homepass = validate_indonesia_homepass(
        indonesia,
        contract["countries"]["Indonesia"]["invariants"],
    )
    morocco_imb = gpd.read_file(morocco, layer="IMB")
    if len(morocco_imb) != 17:
        raise AssertionError(
            f"Morocco source Imm label count changed: {len(morocco_imb)}"
        )
    building_boxes = boite[
        boite["MODE_POSE"].fillna("").str.upper().eq("IMMEUBLE")
    ]
    if len(building_boxes) != 17:
        raise AssertionError(
            f"Morocco confirmed PBO IMMEUBLE count changed: {len(building_boxes)}"
        )
    for _, building_box in building_boxes.iterrows():
        if (
            str(building_box.get("MODE_POSE_SOURCE") or "")
            != "PROJECT_OWNER_CONFIRMATION_20260830"
            or str(building_box.get("MODE_POSE_STATUS") or "")
            != "PROJECT_OWNER_CONFIRMED"
            or str(building_box.get("FUNCTION_ROLE") or "")
            != "BUILDING_ACCESS_BOX"
            or "UNIQUE_COLOCATED_IMB_SERVICE_RELATION" not in str(
                building_box.get("CLASSIFICATION_EVIDENCE") or ""
            )
        ):
            raise AssertionError(
                "Morocco PBO IMMEUBLE lacks the approved exact-relation evidence"
            )
        linked_imbs = morocco_imb[
            morocco_imb["BPE_CODE"].fillna("").eq(building_box["CODE"])
        ]
        if len(linked_imbs) != 1 or not linked_imbs.iloc[0].geometry.equals(
            building_box.geometry
        ):
            raise AssertionError(
                f"Morocco {building_box['CODE']} is not uniquely co-located with its IMB"
            )
    if morocco_imb["SEMANTIC_STATUS"].fillna("").str.upper().eq("HUMAN_VERIFIED").any():
        raise AssertionError("Morocco IMB contains a stale drawing-profile verification")
    unresolved_imbs = morocco_imb[
        morocco_imb["SEMANTIC_STATUS"].fillna("").str.upper().eq(
            "SOURCE_LABEL_RELATION_UNRESOLVED"
        )
    ]
    if len(unresolved_imbs):
        raise AssertionError("Morocco still contains an unresolved source IMB relation")
    imm_08 = morocco_imb[
        morocco_imb["NOM_BATIMENT"].fillna("").str.casefold().eq("imm 08")
    ]
    pbo_241 = boite[
        boite["CODE"].fillna("").eq("PBO-AGA-ALB-TR2-241")
    ]
    if len(imm_08) != 1 or len(pbo_241) != 1:
        raise AssertionError("Morocco Imm 08 or its source-evidenced PBO is missing")
    imm_08_row = imm_08.iloc[0]
    pbo_241_row = pbo_241.iloc[0]
    if imm_08_row.get("BPE_CODE") != pbo_241_row.get("CODE"):
        raise AssertionError("Morocco Imm 08 service reference is not PBO 241")
    if not imm_08_row.geometry.equals(pbo_241_row.geometry):
        raise AssertionError("Morocco Imm 08 is not exactly co-located with PBO 241")
    if imm_08_row.get("BUILDING_ASSIGNMENT_EVIDENCE") != (
        "GLOBAL_UNIQUE_LABEL_FACE_MATCHING"
    ):
        raise AssertionError("Morocco Imm 08 lacks unique complete matching evidence")
    fdt_code = morocco_fdts[0]["code"]
    linked_count = morocco_fdts[0]["linked_cables"]
    unique_ports = morocco_fdts[0]["unique_source_coordinates"]
    if linked_count < 2 or unique_ports < 2:
        raise AssertionError(
            f"Morocco FDT source-port evidence missing: linked={linked_count}, unique={unique_ports}"
        )
    morocco_cable = gpd.read_file(morocco, layer="CABLE")
    morocco_infrastructure = gpd.read_file(morocco, layer="INFRASTRUCTURE")
    morocco_field_convergence = validate_shared_field_convergence_frames(
        "Morocco", morocco_cable, morocco_infrastructure,
    )
    if not morocco_infrastructure["DERIVATION_RULE_VERSION"].fillna("").eq(
        "INF-CARRIER-v4-NODED-NETWORK"
    ).all():
        raise AssertionError("Morocco INF is not the confirmed noded carrier network")
    if morocco_infrastructure["SOURCE_CABLE_HANDLES"].fillna("").eq("").any():
        raise AssertionError("Morocco noded INF lost source CABLE provenance")
    carrier_union = unary_union(morocco_infrastructure.geometry.tolist())
    carrier_tolerance = geometry_tolerance(
        morocco_infrastructure.crs,
        carrier_union,
    )
    uncovered_lengths = [
        geometry.difference(carrier_union.buffer(carrier_tolerance)).length
        for geometry in morocco_cable.geometry
    ]
    if any(length > carrier_tolerance for length in uncovered_lengths):
        raise AssertionError(
            f"Morocco CABLE is not covered by noded INF: max={max(uncovered_lengths)}"
        )

    ptech = gpd.read_file(indonesia, layer="PTECH")
    infrastructure = gpd.read_file(indonesia, layer="INFRASTRUCTURE")
    resolved = ptech[ptech["TOPOLOGY_STATUS"].fillna("").eq("ON_INFRASTRUCTURE")]
    distances = [
        min(point.geometry.distance(line) for line in infrastructure.geometry)
        for _, point in resolved.iterrows()
    ]
    if any(distance > 1e-8 for distance in distances):
        raise AssertionError(f"Resolved Indonesia PTECH is detached: max={max(distances)}")
    source_offset = ptech[ptech["TOPOLOGY_STATUS"].eq("REVIEW_SOURCE_WALK_OFFSET")]
    expected_ptech = contract["countries"]["Indonesia"]["invariants"]
    assert len(resolved) == expected_ptech["ptech_on_infrastructure"]
    assert len(source_offset) == expected_ptech["ptech_source_offset_review"]
    assert source_offset["CONNECTED_INFRASTRUCTURE"].fillna("").eq("").all()

    cable = gpd.read_file(indonesia, layer="CABLE")
    isite = gpd.read_file(indonesia, layer="SITE")
    iboite = gpd.read_file(indonesia, layer="BOITE")
    iimb = gpd.read_file(indonesia, layer="IMB")
    indonesia_field_convergence = validate_shared_field_convergence_frames(
        "Indonesia", cable, infrastructure,
    )
    if not cable["TYPE_PROP"].fillna("").eq("CONSTRUCTION").all():
        raise AssertionError("Indonesia planned CABLE TYPE_PROP is incomplete")
    if cable["DIAMETRE"].notna().any():
        raise AssertionError("Indonesia CABLE diameter was filled without a matched product spec")
    if not isite["COMMUNE"].fillna("").eq("HUTABOHU").all():
        raise AssertionError("Indonesia SITE commune extraction changed")
    if not isite["FABRIQUANT"].fillna("").eq("FiberHome").all():
        raise AssertionError("Indonesia SITE reviewed manufacturer default changed")
    if set(isite["REF_PRODUIT"].fillna("")) != {"FDT 48F", "FDT 72F"}:
        raise AssertionError("Indonesia FDT block-capacity product descriptions changed")
    if not isite["MODE_POSE"].fillna("").eq("AERIEN").all():
        raise AssertionError("Indonesia SITE exact APPUI co-location should map to AERIEN")
    if not iboite["VILLE"].fillna("").eq("LIMBOTO BARAT").all():
        raise AssertionError("Indonesia BOITE city hierarchy extraction changed")
    if not iboite["REF_BPE"].fillna("").eq("FAT 16F").all():
        raise AssertionError("Indonesia BOITE generic product description changed")
    for field in ("NB_LOGEMENT", "NB_FIBRE_UTIL"):
        if iboite[field].isna().any():
            raise AssertionError(f"Indonesia BOITE {field} still has unresolved service sets")
    if not ptech["VILLE"].fillna("").eq("LIMBOTO BARAT").all():
        raise AssertionError("Indonesia PTECH city hierarchy extraction changed")
    if not ptech["NATURE"].fillna("").eq("AUTRE").all():
        raise AssertionError("Indonesia PTECH reviewed nature default changed")
    if not ptech["TYPE_APPUI"].fillna("").eq("S").all():
        raise AssertionError("Indonesia PTECH reviewed support type default changed")
    planned_poles = ptech[ptech["SOURCE_LAYER"].fillna("").str.match(r"(?i)^NEW POLE 7-")]
    existing_poles = ptech[ptech["SOURCE_LAYER"].fillna("").str.match(r"(?i)^EXISTING POLE$")]
    if len(planned_poles) != 118 or not planned_poles["HAUTEUR_APPUI"].fillna(-1).eq(7).all():
        raise AssertionError("Indonesia source-layer pole height extraction changed")
    if len(existing_poles) != 49 or existing_poles["HAUTEUR_APPUI"].notna().any():
        raise AssertionError("Indonesia existing poles received an invented height")
    if ptech["EFFORT_APPUI"].notna().any():
        raise AssertionError("Indonesia pole effort was filled without direct evidence")
    for field, expected in (
        ("VILLE", "LIMBOTO BARAT"), ("COMMUNE", "HUTABOHU"),
        ("PROVINCE", "GORONTALO REGENCY"), ("REGION", "GORONTALO"),
        ("RACCORDEMENT", "AERIEN"),
    ):
        if not iimb[field].fillna("").eq(expected).all():
            raise AssertionError(f"Indonesia IMB {field} enrichment changed")
    residential = iimb[iimb["SOURCE_PREMISE_LABEL"].fillna("").str.fullmatch(r"\d+")]
    public = iimb[~iimb.index.isin(residential.index)]
    if len(residential) != 679 or not residential["TYPE_CLIENT"].fillna("").eq("RESIDENTIEL").all():
        raise AssertionError("Indonesia numeric Homepass classification changed")
    if len(public) != 3 or not public["TYPE_CLIENT"].fillna("").eq("ADMINISTRATION").all():
        raise AssertionError("Indonesia named public-service classification changed")
    indonesia_cable_delivery = validate_indonesia_cable_frames(
        cable,
        infrastructure,
        isite,
        iboite,
        iimb,
        contract["countries"]["Indonesia"]["invariants"],
    )
    indonesia_cable_delivery["model_walk_junctions"] = validate_model_walk_junctions(
        cable, ptech, isite,
        contract["countries"]["Indonesia"]["invariants"].get("model_walk_junctions", []),
    )
    indonesia_infrastructure_delivery = validate_indonesia_infrastructure_frames(
        infrastructure,
        ptech,
        cable,
        contract["countries"]["Indonesia"]["invariants"],
    )
    review_gpkg = next((indonesia.parents[1] / "review").glob("*.gpkg"))
    assembly_review = read_optional_layer(review_gpkg, "CABLE_ASSEMBLY_REVIEW")
    delivery_review = read_optional_layer(review_gpkg, "CABLE_DELIVERY_REVIEW")
    expected_review = contract["countries"]["Indonesia"]["invariants"][
        "cable_review_counts"
    ]
    actual_review = {
        "assembly": len(assembly_review),
        "delivery": len(delivery_review),
    }
    if actual_review != expected_review:
        raise AssertionError(
            f"Indonesia CABLE review counts changed: expected={expected_review}, "
            f"actual={actual_review}"
        )
    if len(assembly_review) and not assembly_review["REVIEW_REASON"].fillna("").isin(
        {"UNRESOLVED_NON_DEVICE_BRANCH", "UNRESOLVED_PATH_ENDPOINT"}
    ).all():
        raise AssertionError("Indonesia CABLE assembly review reason changed")
    if len(delivery_review) and not delivery_review["DELIVERY_STATUS"].fillna("").eq(
        "REVIEW_UNREACHABLE_FROM_CONFIGURED_ROOT"
    ).all():
        raise AssertionError("Indonesia CABLE delivery review reason changed")
    fat_cable_evidence = validate_indonesia_fat_cable_evidence(
        iboite,
        cable,
        assembly_review,
        delivery_review,
        contract["countries"]["Indonesia"]["invariants"],
    )

    mounted = iboite[
        iboite["MOUNT_GEOMETRY_STATUS"].fillna("").isin(
            {"COLOCATED_ON_OPTICAL_CABLE", "COLOCATED_ON_PTECH"}
        )
    ]
    ptech_by_code = {
        str(row["CODE"]): row.geometry for _, row in ptech.iterrows()
        if str(row.get("CODE") or "").strip()
    }
    mount_distances = [
        row.geometry.distance(ptech_by_code[str(row["SUPPORT_POLE"])])
        for _, row in mounted.iterrows()
        if str(row.get("SUPPORT_POLE") or "") in ptech_by_code
    ]
    if any(distance > 1e-8 for distance in mount_distances):
        raise AssertionError("Mounted BOITE/PTECH records are not co-located")
    fats = iboite[iboite["TYPE"].fillna("").str.upper().eq("FAT")]
    if len(fats) != 43:
        raise AssertionError(f"Indonesia FAT source count changed: {len(fats)}")
    if fats["CODE_PTC"].fillna("").astype(str).str.strip().eq("").any():
        raise AssertionError("Indonesia FAT without PTECH CODE_PTC")
    fat_distances = [
        row.geometry.distance(ptech_by_code[str(row["CODE_PTC"])])
        for _, row in fats.iterrows()
        if str(row.get("CODE_PTC") or "") in ptech_by_code
    ]
    if len(fat_distances) != len(fats) or any(distance > 1e-8 for distance in fat_distances):
        raise AssertionError("Indonesia FAT/PTECH invariant is not exact")
    if not fats["CAPACITE"].fillna(-1).eq(16).all():
        raise AssertionError("Indonesia FAT capacity is not uniformly 16")

    zone_counts = {}
    for country, gpkg, shape_dir in (
        ("Morocco", morocco, mshape),
        ("Indonesia", indonesia, ishape),
    ):
        frames = {
            layer_name: gpd.read_file(gpkg, layer=layer_name)
            for layer_name in LAYERS
        }
        for layer_name in LAYERS:
            portable = gpd.read_file(shape_dir / f"{layer_name}.shp")
            if len(frames[layer_name]) != len(portable):
                raise AssertionError(
                    f"{country} {layer_name} count changed: "
                    f"GPKG={len(frames[layer_name])}, Shapefile={len(portable)}"
                )
        expected_zone = {
            **contract["countries"][country]["invariants"],
            "zpm_count": contract["countries"][country]["layer_counts"]["ZPM"],
            "znro_count": contract["countries"][country]["layer_counts"]["ZNRO"],
        }
        zone_counts[country.lower()] = validate_zone_reference_frames(
            frames, expected_zone,
        )

    report = {
        "regression_contract": {
            "path": str(CONTRACT_PATH),
            "baseline_date": contract["baseline_date"],
            "countries": contract_result,
        },
        "qgis_value_domains": qgis_value_domains,
        "morocco": {
            "fdt_code": fdt_code,
            "linked_cables": linked_count,
            "unique_source_ports": unique_ports,
            "fdts": morocco_fdts,
            "boite_labels": int(boite["DISPLAY_LABEL"].fillna("").astype(str).str.strip().ne("").sum()),
            "boite_total": len(boite),
            "boite_immeuble_installations": int(
                boite["MODE_POSE"].fillna("").str.upper().eq("IMMEUBLE").sum()
            ),
            "imb_total": len(morocco_imb),
            "imb_unresolved_service_relation": len(unresolved_imbs),
            "imm_08_service_boite": imm_08_row.get("BPE_CODE"),
            "imm_08_service_distance": float(
                imm_08_row.geometry.distance(pbo_241_row.geometry)
            ),
            "noded_infrastructure": len(morocco_infrastructure),
            "max_uncovered_cable_length": max(uncovered_lengths, default=0.0),
            "service_zones": zone_counts["morocco"],
            "field_convergence": morocco_field_convergence,
        },
        "indonesia": {
            "homepass_service_relationships": indonesia_homepass,
            "ptech_total": len(ptech),
            "ptech_on_infrastructure": sum(distance <= 1e-8 for distance in distances),
            "ptech_unresolved": len(ptech) - len(resolved),
            "ptech_max_distance": max(distances) if distances else 0.0,
            "ptech_labels": ptech["DISPLAY_LABEL"].value_counts(dropna=False).to_dict(),
            "ptech_identifier_nonempty": int(
                ptech["CODE"].fillna("").astype(str).str.strip().ne("").sum()
            ),
            "cable_total": len(cable),
            "cable_delivery": indonesia_cable_delivery,
            "infrastructure_delivery": indonesia_infrastructure_delivery,
            "cable_review": actual_review,
            "fat_cable_evidence": fat_cable_evidence,
            "colocated_boite_ptech": len(mount_distances),
            "fat_ptech_exact": len(fat_distances),
            "fat_capacity_16": int(fats["CAPACITE"].eq(16).sum()),
            "service_zones": zone_counts["indonesia"],
            "fdts": indonesia_fdts,
            "field_convergence": indonesia_field_convergence,
        },
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Validate canonical or staged Indonesia/Morocco deliveries.",
    )
    parser.add_argument(
        "--candidate-root", type=Path,
        help="Delivery root containing Indonesia and Morocco; defaults to final.",
    )
    arguments = parser.parse_args()
    main(candidate_root=arguments.candidate_root)

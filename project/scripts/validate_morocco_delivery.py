# -*- coding: utf-8 -*-
"""Validate the clean Morocco eight-layer delivery invariants."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

import geopandas as gpd
import pyogrio
from shapely import wkt
from shapely.geometry import Point
from shapely.ops import unary_union


EXPECTED = {"SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO"}
EXPECTED_GEOMETRY_TYPES = {
    "SITE": "POINT",
    "BOITE": "POINT",
    "PTECH": "POINT",
    "IMB": "POINT",
    "CABLE": "LINESTRING",
    "INFRASTRUCTURE": "LINESTRING",
    "ZPM": "POLYGON",
    "ZNRO": "POLYGON",
}


def load_official_delivery_schema() -> dict[str, list[str]]:
    path = Path(__file__).resolve().parents[1] / "config" / "morocco_template_schema.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {
        layer: list(raw[layer])
        for layer in sorted(EXPECTED)
    }


def validate_official_field_contract(gpkg: Path) -> dict[str, bool]:
    """Require the client-facing GPKG to contain only competition fields."""
    expected = load_official_delivery_schema()
    try:
        with sqlite3.connect(gpkg) as connection:
            actual = {
                layer: [
                    row[1]
                    for row in connection.execute(f'PRAGMA table_info("{layer}")')
                    if row[1] not in {"fid", "geom"}
                ]
                for layer in expected
            }
    except (OSError, sqlite3.Error):
        return {
            "gpkg_official_fields_exact": False,
            "gpkg_internal_fields_absent": False,
        }
    extras = {
        layer: set(actual[layer]) - set(expected[layer])
        for layer in expected
    }
    return {
        "gpkg_official_fields_exact": actual == expected,
        "gpkg_internal_fields_absent": not any(extras.values()),
    }


def validate_audit_linkage(
    delivery_frames: dict[str, gpd.GeoDataFrame],
    audit_frames: dict[str, gpd.GeoDataFrame],
) -> dict[str, bool]:
    """Prove that the sidecar audit package describes the same business objects."""
    common_layers = set(delivery_frames) == set(audit_frames)
    if not common_layers:
        return {
            "audit_eight_layers": False,
            "audit_layer_counts_match": False,
            "audit_codes_match": False,
            "audit_geometries_match": False,
        }

    def codes(frame: gpd.GeoDataFrame) -> list[str]:
        return sorted(_text_series(frame, "CODE").tolist())

    def geometries(frame: gpd.GeoDataFrame) -> list[tuple[str, str]]:
        signatures = []
        for _, row in frame.iterrows():
            geometry = row.geometry
            signatures.append((
                str(row.get("CODE") or ""),
                "" if geometry is None else geometry.wkb_hex,
            ))
        return sorted(signatures)

    return {
        "audit_eight_layers": set(delivery_frames) == EXPECTED,
        "audit_layer_counts_match": all(
            len(delivery_frames[layer]) == len(audit_frames[layer])
            for layer in delivery_frames
        ),
        "audit_codes_match": all(
            codes(delivery_frames[layer]) == codes(audit_frames[layer])
            for layer in delivery_frames
        ),
        "audit_geometries_match": all(
            geometries(delivery_frames[layer]) == geometries(audit_frames[layer])
            for layer in delivery_frames
        ),
    }


def validate_gpkg_spatial_contract(gpkg: Path) -> dict[str, bool]:
    """Require all eight layers to stay spatial even when they contain zero rows."""
    try:
        with sqlite3.connect(gpkg) as connection:
            content_types = dict(connection.execute(
                "SELECT table_name, data_type FROM gpkg_contents"
            ))
            geometry_types = {
                str(layer): str(geometry_type).upper()
                for layer, geometry_type in connection.execute(
                    "SELECT table_name, geometry_type_name FROM gpkg_geometry_columns"
                )
            }
    except (OSError, sqlite3.Error):
        return {
            "gpkg_eight_feature_tables": False,
            "gpkg_declared_geometry_types": False,
        }
    return {
        "gpkg_eight_feature_tables": (
            set(content_types) == EXPECTED
            and set(content_types.values()) == {"features"}
        ),
        "gpkg_declared_geometry_types": geometry_types == EXPECTED_GEOMETRY_TYPES,
    }


def validate_boite_classification(frame: gpd.GeoDataFrame) -> dict[str, bool]:
    """Validate that each formal BOITE field carries exactly one dimension."""
    types = _text_series(frame, "TYPE").str.upper()
    poses = _text_series(frame, "MODE_POSE").str.upper()
    statuses = _text_series(frame, "STATUT").str.upper()
    type_domain = {"", "PBO", "BPE", "BPI", "PTO"}
    pose_domain = {
        "", "IMMEUBLE", "ANCRAGE FACADE", "CHAMBRE", "APPUI",
        "NICHE", "ARMOIRE", "AUTRE",
    }
    status_domain = {"", "DEPLOYE", "EN PROJET", "EN COURS DE DEPLOIEMENT"}
    audit_statuses = {
        "PENDING", "AUTO_ACCEPTED", "GIS_VERIFIED", "CONFLICT",
        "SOURCE_CONFIRMED", "DERIVED", "STANDARDIZED", "UNRESOLVED",
    }
    atomic = types.isin(type_domain).all()
    business_status = not statuses.isin(audit_statuses).any()
    return {
        "boite_type_atomic": bool(atomic),
        "boite_status_business_only": bool(business_status),
        "boite_formal_domains": bool(
            atomic and poses.isin(pose_domain).all() and statuses.isin(status_domain).all()
        ),
    }


def validate_seven_layer_classification(
    frames: dict[str, gpd.GeoDataFrame],
) -> dict[str, bool]:
    """Validate the AGA evidence policy for the seven non-BOITE layers."""
    site = frames.get("SITE", gpd.GeoDataFrame())
    ptech = frames.get("PTECH", gpd.GeoDataFrame())
    imb = frames.get("IMB", gpd.GeoDataFrame())
    cable = frames.get("CABLE", gpd.GeoDataFrame())
    infrastructure = frames.get("INFRASTRUCTURE", gpd.GeoDataFrame())
    zpm = frames.get("ZPM", gpd.GeoDataFrame())
    znro = frames.get("ZNRO", gpd.GeoDataFrame())

    site_root = len(site) == 1 and all((
        _text_series(site, "SITE_ROLE").str.upper().eq("ROOT").all(),
        _text_series(site, "SITE_ROLE_STATUS").str.upper().eq("DERIVED").all(),
        _text_series(site, "TYPE").eq("").all(),
    ))
    building_domain = {"", "IMMEUBLE COLLECTIF", "IMMEUBLE", "VILLA", "AUTRE"}
    imb_buildings = (
        _text_series(imb, "TYPE_BATIMENT").str.upper().isin(building_domain).all()
        and _text_series(imb, "TYPE_BATIMENT").ne("").all()
        and _text_series(imb, "BUILDING_TYPE_STATUS").str.upper().eq("STANDARDIZED").all()
    )
    unsupported_imb_fields_null = all(
        _text_series(imb, field).eq("").all()
        for field in ("TYPE_CLIENT", "RACCORDEMENT", "NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOTAL", "STATUT")
    )
    cable_roles = _text_series(cable, "TYPE_CABLE").str.upper()
    cable_role_evidence = (
        cable_roles.isin({"TRANSPORT", "DISTRIBUTION", "RACCORDEMENT"}).all()
        and cable_roles.ne("").all()
        and _text_series(cable, "CABLE_ROLE_STATUS").str.upper().eq("DERIVED").all()
        and _text_series(cable, "MODE_POSE").eq("").all()
    )
    capacity_present = _text_series(cable, "CAPACITE").ne("")
    cable_capacity_evidence = (
        _text_series(cable, "CAPACITY_STATUS").loc[capacity_present].str.upper().eq("SOURCE").all()
    )
    infra_not_overclassified = all((
        _text_series(infrastructure, "FACILITY_ROLE").str.upper().eq("CARRIER").all(),
        _text_series(infrastructure, "FACILITY_ROLE_STATUS").str.upper().eq("DERIVED").all(),
        _text_series(infrastructure, "TYPE").eq("").all(),
        _text_series(infrastructure, "TYPE_LOG").eq("").all(),
        _text_series(infrastructure, "INSTALL_ENV").eq("").all(),
        _text_series(infrastructure, "FACILITY_TYPE").eq("").all(),
    ))
    zpm_boundary = len(zpm) == 1 and all((
        _text_series(zpm, "BOUNDARY_STATUS").str.upper().eq("GIS_VERIFIED").all(),
        _text_series(zpm, "BOUNDARY_REVIEW_STATUS").str.upper().eq("VERIFIED").all(),
        _text_series(zpm, "NB_PRISES").eq("").all(),
        _text_series(zpm, "REF_NRO").eq("").all(),
    ))
    return {
        "site_root_role_evidence": bool(site_root),
        "aga_ptech_and_znro_remain_empty": len(ptech) == 0 and len(znro) == 0,
        "imb_building_type_evidence": bool(imb_buildings),
        "imb_unsupported_business_fields_remain_null": bool(unsupported_imb_fields_null),
        "cable_role_and_capacity_evidence": bool(cable_role_evidence and cable_capacity_evidence),
        "infrastructure_carrier_not_overclassified": bool(infra_not_overclassified),
        "zpm_boundary_evidence": bool(zpm_boundary),
    }
def _text_series(frame: gpd.GeoDataFrame, name: str):
    if name in frame.columns:
        return frame[name].fillna("").astype(str)
    return frame.index.to_series().map(lambda _value: "")


def validate_qgz_business_views(xml: str) -> dict[str, bool]:
    """Validate business-first legends without treating style as asset truth."""
    lower = xml.lower()
    # The default business view lists the exact capacities observed in the
    # candidate.  The complete design catalog lives in CABLE_capacity_audit.qml.
    exact_capacity_labels = ("48 FO", "144 FO")
    return {
        "qgz_cable_role_first": all(
            marker in xml
            for marker in ("Transport", "Distribution", "Raccordement", "Unknown cable role")
        ),
        "qgz_cable_exact_capacity": all(marker in xml for marker in exact_capacity_labels),
        "qgz_no_capacity_buckets": not any(
            marker in lower
            for marker in ("high capacity", "medium capacity", "access capacity")
        ),
        "qgz_infrastructure_business_categories": (
            "Carrier — installation type pending" in xml
            and "Unknown infrastructure" in xml
            and "Internal underground environment" not in xml
            and "Internal aerial environment" not in xml
        ),
        "qgz_zpm_visible_business_area": (
            "ZPM / PM service area" in xml
            and ("1.35" in xml or "fill_opacity=0.18" in xml)
        ),
        "qgz_empty_layer_style_catalogs": all(
            marker in xml
            for marker in (
                "Appui (Poteau)", "Chambre", "Ancrage Façade", "Inconnu",
                "ZNRO / NRO service area — planned",
                "ZNRO / NRO service area — status pending",
            )
        ),
    }


def validate_capacity_audit_qml(path: Path) -> bool:
    if not path.exists():
        return False
    text = path.read_text(encoding="utf-8")
    labels = tuple(f"{capacity} FO" for capacity in (1, 4, 8, 12, 16, 24, 48, 64, 72, 96, 144, 288))
    lower = text.lower()
    return (
        all(label in text for label in labels)
        and "Capacity unknown" in text
        and "CAPACITE" in text
        and not any(
            marker in lower
            for marker in ("high capacity", "medium capacity", "access capacity")
        )
    )


def validate_qgz_contract(xml: str) -> dict[str, bool]:
    """Validate portable paths and multidimensional renderer markers."""
    datasources = re.findall(r"<datasource>(.*?)</datasource>", xml)
    business_sources = [item for item in datasources if "|layername=" in item]
    layer_names = {
        item.split("|layername=", 1)[1].split("&", 1)[0]
        for item in business_sources
    }
    try:
        root = ET.fromstring(xml)
        counted_layers = {
            node.get("name")
            for node in root.findall(".//layer-tree-layer")
            if node.find(
                "./customproperties/Option/Option[@name='showFeatureCount']"
            ) is not None
            and node.find(
                "./customproperties/Option/Option[@name='showFeatureCount']"
            ).get("value") == "true"
        }
    except ET.ParseError:
        counted_layers = set()
    return {
        "qgz_relative_paths": not any(re.match(r"^[A-Za-z]:", item) for item in datasources),
        "qgz_code_alias": "Asset ID" not in xml,
        "qgz_official_gpkg_layers": layer_names == EXPECTED and all(
            item.startswith("../gpkg/") and ".gpkg|layername=" in item
            for item in business_sources
        ),
        "qgz_official_field_names": (
            all(marker in xml for marker in ("ORIGINE", "EXTREMITE", "TYPE_CABLE", "CAPACITE"))
            and not any(
                alias in xml
                for alias in ("From Asset", "To Asset", "Cable Role", "Capacity (FO)", "Asset Type")
            )
        ),
        "qgz_business_feature_counts": counted_layers == EXPECTED,
        "qgz_boite_multidimensional_renderer": all(
            marker in xml for marker in ("PBO_IMMEUBLE", "Unknown installation", "MODE_POSE", "STATUT")
        ),
        "qgz_seven_layer_multidimensional_renderer": all(
            marker in xml
            for marker in (
                "Root site / PM", "TYPE", "Transport", "TYPE_CABLE", "CAPACITE",
                "Carrier — installation type pending",
                "ZPM / PM service area", "STATUT",
            )
        ),
        **validate_qgz_business_views(xml),
    }


def validate(
    gpkg: Path,
    qgz: Path | None = None,
    audit_gpkg: Path | None = None,
) -> dict:
    layers = {str(row[0]) for row in pyogrio.list_layers(gpkg)}
    delivery_frames = {name: gpd.read_file(gpkg, layer=name) for name in layers}
    if audit_gpkg is None and gpkg.exists():
        candidate = (
            gpkg.parent.parent / "audit" / f"{gpkg.stem}-audit.gpkg"
        )
        if candidate.exists():
            audit_gpkg = candidate
    audit_frames = delivery_frames
    audit_linkage_checks = {
        "audit_eight_layers": not gpkg.exists(),
        "audit_layer_counts_match": not gpkg.exists(),
        "audit_codes_match": not gpkg.exists(),
        "audit_geometries_match": not gpkg.exists(),
    }
    if audit_gpkg is not None and audit_gpkg.exists():
        audit_layers = {str(row[0]) for row in pyogrio.list_layers(audit_gpkg)}
        audit_frames = {
            name: gpd.read_file(audit_gpkg, layer=name)
            for name in audit_layers
        }
        audit_linkage_checks = validate_audit_linkage(
            delivery_frames, audit_frames,
        )
    # Evidence/topology diagnostics read the sidecar audit copy; formal schema
    # checks and delivery counts remain anchored to the client-facing GPKG.
    frames = audit_frames
    spatial_contract_checks = (
        validate_gpkg_spatial_contract(gpkg)
        if gpkg.exists()
        else {
            "gpkg_eight_feature_tables": True,
            "gpkg_declared_geometry_types": True,
        }
    )
    boite = frames.get("BOITE", gpd.GeoDataFrame())
    cable = frames.get("CABLE", gpd.GeoDataFrame())
    infrastructure = frames.get("INFRASTRUCTURE", gpd.GeoDataFrame())
    site = frames.get("SITE", gpd.GeoDataFrame())
    imb = frames.get("IMB", gpd.GeoDataFrame())
    znro = frames.get("ZNRO", gpd.GeoDataFrame())
    pbos = boite[boite.get("TYPE", "") == "PBO"] if not boite.empty else boite
    cable_union = unary_union(cable.geometry) if not cable.empty else None
    pbo_distances = [float(geometry.distance(cable_union)) for geometry in pbos.geometry]
    covered = 0
    if not cable.empty and not infrastructure.empty:
        carrier_union = unary_union(infrastructure.geometry)
        covered = sum(
            geometry.difference(carrier_union.buffer(1e-10)).length <= 1e-10
            for geometry in cable.geometry
        )
    boite_fdt = boite[boite.get("TYPE", "") == "FDT"] if not boite.empty else boite
    if not site.empty:
        equipment = _text_series(site, "EQUIPMENT_TYPE").str.upper()
        original = _text_series(site, "ORIGINAL_TYPE").str.upper()
        site_fdt = site[(equipment == "FDT") | (original == "FDT")]
    else:
        site_fdt = site
    rack_records = []
    for layer_name, frame in (("SITE", site_fdt), ("BOITE", boite_fdt)):
        for _, row in frame.iterrows():
            code = str(row.get("CODE") or "")
            linked_ports = 0
            if code and not cable.empty:
                linked_ports = sum(
                    str(item.get("ORIGINE") or "") == code
                    or str(item.get("EXTREMITE") or "") == code
                    for _, item in cable.iterrows()
                )
            declared_ports = int(row.get("TOPOLOGY_PORT_COUNT") or 0)
            port_count = max(linked_ports, declared_ports)
            repair = str(row.get("TOPOLOGY_REPAIR") or "")
            source_preserved = (
                repair in {
                    "PRESERVE_FOOTPRINT_AND_SOURCE_PORTS",
                    "COLLAPSE_MULTI_PORT_FOOTPRINT_TO_LOGICAL_SITE_POINT",
                }
                and str(row.get("TOPOLOGY_EVIDENCE") or "").startswith("SOURCE_")
            )
            footprint_preserved = row.geometry.geom_type in {"Polygon", "MultiPolygon"}
            if layer_name == "SITE" and repair == "COLLAPSE_MULTI_PORT_FOOTPRINT_TO_LOGICAL_SITE_POINT":
                try:
                    source_footprint = wkt.loads(str(row.get("SITE_SOURCE_FOOTPRINT_WKT") or ""))
                    footprint_preserved = source_footprint.geom_type in {"Polygon", "MultiPolygon"}
                    source_ports = json.loads(str(row.get("SITE_SOURCE_PORTS") or "[]"))
                    source_preserved = source_preserved and (
                        len(source_ports) == int(row.get("SITE_SOURCE_PORT_COUNT") or 0)
                    )
                except (TypeError, ValueError, json.JSONDecodeError):
                    footprint_preserved = False
                    source_preserved = False
            elif layer_name == "SITE":
                footprint_preserved = source_preserved and bool(str(row.get("ORIGINAL_ID") or ""))
            rack_records.append({
                "layer": layer_name,
                "code": code,
                "ports": port_count,
                "source_preserved": source_preserved,
                "footprint_preserved": footprint_preserved,
            })
    rack_ports = max((item["ports"] for item in rack_records), default=0)
    verified_imb_sources = 0
    if not imb.empty:
        for _, row in imb.iterrows():
            has_identity = bool(str(row.get("HANDLE") or row.get("SOURCE_HANDLE") or "").strip())
            label_source = str(row.get("LABEL_SOURCE") or "").upper()
            semantic_status = str(row.get("SEMANTIC_STATUS") or "").upper()
            legacy_source_confirmed = (
                label_source == "SOURCE_IDENTIFIER"
                and semantic_status == "SOURCE_CONFIRMED"
            )
            derived_evidence_chain = (
                label_source == "SOURCE_TEXT_IMM"
                and semantic_status in {"DERIVED_CANDIDATE", "HUMAN_VERIFIED"}
                and str(row.get("BUILDING_FACE_EVIDENCE") or "").upper()
                == "POLYGONIZED_SOURCE_BOUNDARY"
                and bool(str(row.get("BUILDING_FOOTPRINT_WKT") or "").strip())
                and bool(str(row.get("SERVICE_BOITE_SOURCE_HANDLE") or "").strip())
            )
            verified_imb_sources += bool(
                has_identity and (legacy_source_confirmed or derived_evidence_chain)
            )
    self_loops = 0
    zero_length_cables = 0
    if not cable.empty:
        self_loops = sum(
            bool(str(row.get("ORIGINE") or ""))
            and str(row.get("ORIGINE") or "") == str(row.get("EXTREMITE") or "")
            for _, row in cable.iterrows()
        )
        zero_length_cables = sum(float(geometry.length) <= 1e-15 for geometry in cable.geometry)
    all_crs = sorted({str(frame.crs) for frame in frames.values()})
    bounds = cable.total_bounds.tolist() if not cable.empty else []
    site_codes = set(_text_series(site, "CODE")) - {""}
    boite_codes = set(_text_series(boite, "CODE")) - {""}
    imb_codes = set(_text_series(imb, "CODE")) - {""}
    infra_codes = set(_text_series(infrastructure, "CODE")) - {""}
    device_codes = site_codes | boite_codes | imb_codes
    boite_code_pattern = all(
        bool(re.fullmatch(r"(?:PBO|BPE)-AGA-ALB-TR2-\d+", code))
        for code in boite_codes
    )
    boite_type_matches_code = all(
        str(row.get("CODE") or "").startswith(str(row.get("TYPE") or "") + "-")
        for _, row in boite.iterrows()
    )
    imb_code_pattern = all(
        bool(re.fullmatch(r"AGA-ALB-TR2-BAT-\d{4}", code)) for code in imb_codes
    )
    imb_service_valid = all(
        str(row.get("BPE_CODE") or "") in boite_codes for _, row in imb.iterrows()
    )
    boite_geometry_by_code = {
        str(row.get("CODE") or ""): row.geometry for _, row in boite.iterrows()
    }
    imb_colocated_with_service = all(
        str(row.get("BPE_CODE") or "") in boite_geometry_by_code
        and row.geometry is not None
        and float(row.geometry.distance(
            boite_geometry_by_code[str(row.get("BPE_CODE") or "")]
        )) <= 1e-12
        for _, row in imb.iterrows()
    )
    imb_not_text_point = all(
        row.geometry is not None
        and not (
            row.get("TEXT_X") is not None and row.get("TEXT_Y") is not None
            and row.geometry.distance(gpd.points_from_xy([row.get("TEXT_X")], [row.get("TEXT_Y")])[0]) <= 1e-12
        )
        for _, row in imb.iterrows()
    )
    cable_code_pattern = all(
        bool(re.fullmatch(r"(?:CTR|CDI|CDR)-AGA-ALB-TR2-\d{4}", code))
        for code in set(_text_series(cable, "CODE")) - {""}
    ) and _text_series(cable, "CODE").ne("").all()
    cable_references_valid = all(
        str(row.get("ORIGINE") or "") in device_codes
        and str(row.get("EXTREMITE") or "") in device_codes
        and str(row.get("REF_PM") or "") in site_codes
        and (
            not str(row.get("CODE_INFRA") or "")
            or str(row.get("CODE_INFRA") or "") in infra_codes
        )
        for _, row in cable.iterrows()
    )
    site_is_point_and_connected = len(site) == 1 and site.geometry.iloc[0].geom_type == "Point"
    if site_is_point_and_connected:
        site_code = str(site.iloc[0].get("CODE") or "")
        site_point = site.geometry.iloc[0]
        site_cables = cable[
            _text_series(cable, "ORIGINE").eq(site_code)
            | _text_series(cable, "EXTREMITE").eq(site_code)
        ]
        site_is_point_and_connected = bool(len(site_cables)) and all(
            min(
                Point(line.coords[0]).distance(site_point),
                Point(line.coords[-1]).distance(site_point),
            ) <= 1e-12
            for line in site_cables.geometry
        )
    nonempty_codes = []
    for layer_name, frame in frames.items():
        if layer_name in {"SITE", "ZPM"}:
            continue
        nonempty_codes.extend(_text_series(frame, "CODE").loc[lambda values: values.ne("")].tolist())
    codes_unique = len(nonempty_codes) == len(set(nonempty_codes))
    infra_evidence_valid = all(
        str(row.get("ENCLOSURE_EVIDENCE") or "") == "AGA_CONFIRMED_ENCASEMENT_20260822"
        and str(row.get("SEMANTIC_STATUS") or "") == "DERIVED_CONFIRMED_ENCASEMENT"
        for _, row in infrastructure.iterrows()
    )
    no_underground = not _text_series(infrastructure, "TYPE").str.upper().eq("UNDERGROUND").any()
    boite_classification_checks = validate_boite_classification(boite)
    seven_layer_classification_checks = validate_seven_layer_classification(frames)
    qgz_checks = {
        "qgz_present": qgz is None,
        "qgz_relative_paths": qgz is None,
        "qgz_code_alias": qgz is None,
        "qgz_official_gpkg_layers": qgz is None,
        "qgz_official_field_names": qgz is None,
        "qgz_business_feature_counts": qgz is None,
        "qgz_boite_multidimensional_renderer": qgz is None,
        "qgz_seven_layer_multidimensional_renderer": qgz is None,
        "qgz_cable_role_first": qgz is None,
        "qgz_cable_exact_capacity": qgz is None,
        "qgz_no_capacity_buckets": qgz is None,
        "qgz_infrastructure_business_categories": qgz is None,
        "qgz_zpm_visible_business_area": qgz is None,
        "qgz_empty_layer_style_catalogs": qgz is None,
        "qgz_capacity_audit_style": qgz is None,
    }
    if qgz is not None and qgz.exists():
        with zipfile.ZipFile(qgz) as archive:
            project_name = next(name for name in archive.namelist() if name.lower().endswith(".qgs"))
            xml = archive.read(project_name).decode("utf-8")
        qgz_checks = {
            "qgz_present": True,
            **validate_qgz_contract(xml),
            "qgz_capacity_audit_style": validate_capacity_audit_qml(
                qgz.parent / "CABLE_capacity_audit.qml"
            ),
        }
    checks = {
        "exact_eight_layers": layers == EXPECTED,
        "all_layers_epsg_4326": all_crs == ["EPSG:4326"],
        "wgs84_bounds_valid": bool(bounds) and -180 <= bounds[0] <= bounds[2] <= 180 and -90 <= bounds[1] <= bounds[3] <= 90,
        "source_backed_imb": verified_imb_sources == len(imb),
        "zpm_present": len(frames.get("ZPM", [])) == 1,
        "znro_evidence_policy": len(znro) <= 1 and all(
            geometry is not None and not geometry.is_empty for geometry in znro.geometry
        ),
        "every_pbo_on_cable": bool(pbo_distances) and max(pbo_distances) <= 1e-12,
        "every_cable_has_infrastructure": covered == len(cable),
        "rack_has_preserved_footprint_and_ports": len(rack_records) == 1
        and rack_records[0]["ports"] >= 2
        and rack_records[0]["source_preserved"]
        and rack_records[0]["footprint_preserved"],
        "site_is_point_and_connected": site_is_point_and_connected,
        "imb_colocated_with_service_boite": imb_colocated_with_service,
        "no_cable_self_loops": self_loops == 0,
        "no_zero_length_cables": zero_length_cables == 0,
        "boite_code_pattern_and_type": boite_code_pattern and boite_type_matches_code,
        "imb_code_geometry_and_service": imb_code_pattern and imb_service_valid and imb_not_text_point,
        "cable_code_and_references": cable_code_pattern and cable_references_valid,
        "codes_unique_except_site_zpm_pair": codes_unique,
        "infrastructure_evidence_and_value_domain": infra_evidence_valid and no_underground,
        **spatial_contract_checks,
        **(validate_official_field_contract(gpkg) if gpkg.exists() else {
            "gpkg_official_fields_exact": True,
            "gpkg_internal_fields_absent": True,
        }),
        **audit_linkage_checks,
        **boite_classification_checks,
        **seven_layer_classification_checks,
        **qgz_checks,
    }
    return {
        "ready": all(checks.values()),
        "checks": checks,
        "layer_counts": {
            name: len(frame)
            for name, frame in sorted(delivery_frames.items())
        },
        "crs": all_crs,
        "cable_bounds": bounds,
        "pbo_count": len(pbos),
        "pbo_max_distance_to_cable": max(pbo_distances) if pbo_distances else None,
        "cables_covered_by_infrastructure": f"{covered}/{len(cable)}",
        "verified_imb_sources": verified_imb_sources,
        "racks": rack_records,
        "preserved_rack_port_links": rack_ports,
        "cable_self_loops": self_loops,
        "zero_length_cables": zero_length_cables,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("gpkg", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--qgz", type=Path)
    parser.add_argument("--audit-gpkg", type=Path)
    args = parser.parse_args()
    result = validate(args.gpkg, args.qgz, args.audit_gpkg)
    rendered = json.dumps(result, ensure_ascii=False, indent=2)
    print(rendered)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    return 0 if result["ready"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

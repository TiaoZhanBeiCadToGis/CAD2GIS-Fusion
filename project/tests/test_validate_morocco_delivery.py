import json
import sqlite3
from pathlib import Path

import geopandas as gpd
from shapely.geometry import LineString, Point, Polygon

from scripts import validate_morocco_delivery as validator


def test_current_delivery_validator_uses_formal_morocco_qgz_name():
    from scripts.validate_current_deliveries import CURRENT_QGZ_NAMES

    assert CURRENT_QGZ_NAMES["Morocco"] == "AGA-ALB-TR2.qgz"


def _frame(rows, geometries):
    return gpd.GeoDataFrame(rows, geometry=geometries, crs="EPSG:4326")


def _empty():
    return gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs="EPSG:4326")


def test_gpkg_spatial_contract_rejects_generic_empty_geometry_layers(tmp_path):
    gpkg = tmp_path / "generic-empty.gpkg"
    expected_geometry = {
        "SITE": "POINT", "BOITE": "POINT", "PTECH": "POINT", "IMB": "POINT",
        "CABLE": "LINESTRING", "INFRASTRUCTURE": "LINESTRING",
        "ZPM": "POLYGON", "ZNRO": "POLYGON",
    }
    with sqlite3.connect(gpkg) as connection:
        connection.execute(
            "CREATE TABLE gpkg_contents (table_name TEXT, data_type TEXT)"
        )
        connection.execute(
            "CREATE TABLE gpkg_geometry_columns "
            "(table_name TEXT, column_name TEXT, geometry_type_name TEXT, srs_id INTEGER)"
        )
        for layer, geometry_type in expected_geometry.items():
            connection.execute(
                "INSERT INTO gpkg_contents VALUES (?, 'features')", (layer,)
            )
            connection.execute(
                "INSERT INTO gpkg_geometry_columns VALUES (?, 'geom', ?, 4326)",
                (layer, "GEOMETRY" if layer in {"PTECH", "ZNRO"} else geometry_type),
            )

    validate_contract = getattr(validator, "validate_gpkg_spatial_contract", None)
    assert validate_contract is not None
    checks = validate_contract(gpkg)
    assert checks["gpkg_eight_feature_tables"] is True
    assert checks["gpkg_declared_geometry_types"] is False


def test_official_field_contract_rejects_internal_audit_columns(tmp_path):
    schema = validator.load_official_delivery_schema()
    gpkg = tmp_path / "strict-fields.gpkg"
    with sqlite3.connect(gpkg) as connection:
        for layer, fields in schema.items():
            definitions = ", ".join(f'"{name}" TEXT' for name in fields)
            connection.execute(f'CREATE TABLE "{layer}" ({definitions})')

    clean = validator.validate_official_field_contract(gpkg)
    assert clean["gpkg_official_fields_exact"] is True
    assert clean["gpkg_internal_fields_absent"] is True

    with sqlite3.connect(gpkg) as connection:
        connection.execute('ALTER TABLE "CABLE" ADD COLUMN "FIELD_PROVENANCE" TEXT')
    polluted = validator.validate_official_field_contract(gpkg)
    assert polluted["gpkg_official_fields_exact"] is False
    assert polluted["gpkg_internal_fields_absent"] is False


def test_audit_linkage_requires_matching_codes_counts_and_geometries():
    delivery = {
        "CABLE": _frame(
            [{"CODE": "CDI-AGA-ALB-TR2-0001"}],
            [LineString([(0, 0), (1, 1)])],
        )
    }
    audit = {
        "CABLE": _frame(
            [{
                "CODE": "CDI-AGA-ALB-TR2-0001",
                "FIELD_PROVENANCE": '{"TYPE_CABLE":"TOPOLOGY"}',
            }],
            [LineString([(0, 0), (1, 1)])],
        )
    }
    for layer in validator.EXPECTED - {"CABLE"}:
        delivery[layer] = _empty()
        audit[layer] = _empty()
    assert all(validator.validate_audit_linkage(delivery, audit).values())

    audit["CABLE"].at[0, "geometry"] = LineString([(0, 0), (2, 2)])
    checks = validator.validate_audit_linkage(delivery, audit)
    assert checks["audit_layer_counts_match"] is True
    assert checks["audit_codes_match"] is True
    assert checks["audit_geometries_match"] is False


def test_boite_multidimensional_gate_rejects_combined_types_and_audit_statuses():
    frame = _frame([
        {"TYPE": "PBO_IMMEUBLE", "MODE_POSE": "IMMEUBLE", "STATUT": "PENDING"},
        {"TYPE": "BPE", "MODE_POSE": "CHAMBRE", "STATUT": "DEPLOYE"},
    ], [Point(0, 0), Point(1, 1)])
    checks = validator.validate_boite_classification(frame)
    assert checks["boite_type_atomic"] is False
    assert checks["boite_status_business_only"] is False
    assert checks["boite_formal_domains"] is False


def test_boite_multidimensional_gate_accepts_valid_values_and_real_nulls():
    frame = _frame([
        {"TYPE": "PBO", "MODE_POSE": "IMMEUBLE", "STATUT": "DEPLOYE"},
        {"TYPE": "BPE", "MODE_POSE": None, "STATUT": None},
    ], [Point(0, 0), Point(1, 1)])
    assert all(validator.validate_boite_classification(frame).values())


def test_seven_layer_gate_accepts_evidence_gated_dimensions_and_empty_layers():
    frames = {
        "SITE": _frame([{"SITE_ROLE": "ROOT", "SITE_ROLE_STATUS": "DERIVED"}], [Point(0, 0)]),
        "PTECH": _empty(),
        "IMB": _frame([{"TYPE_BATIMENT": "IMMEUBLE", "BUILDING_TYPE_STATUS": "STANDARDIZED"}], [Point(0, 0)]),
        "CABLE": _frame([{"TYPE_CABLE": "TRANSPORT", "CABLE_ROLE_STATUS": "DERIVED", "CAPACITY_STATUS": "SOURCE", "MODE_POSE": None}], [LineString([(0, 0), (1, 1)])]),
        "INFRASTRUCTURE": _frame([{"FACILITY_ROLE": "CARRIER", "FACILITY_ROLE_STATUS": "DERIVED", "TYPE": None, "TYPE_LOG": None}], [LineString([(0, 0), (1, 1)])]),
        "ZPM": _frame([{"BOUNDARY_STATUS": "GIS_VERIFIED", "BOUNDARY_REVIEW_STATUS": "VERIFIED"}], [Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])]),
        "ZNRO": _empty(),
    }
    assert all(validator.validate_seven_layer_classification(frames).values())


def test_seven_layer_gate_rejects_invented_empty_objects_and_unsupported_facts():
    frames = {
        "SITE": _frame([{"SITE_ROLE": "ROOT", "SITE_ROLE_STATUS": "DERIVED"}], [Point(0, 0)]),
        "PTECH": _frame([{"TYPE": "CHAMBRE"}], [Point(1, 1)]),
        "IMB": _frame([{"TYPE_BATIMENT": "IMMEUBLE", "TYPE_CLIENT": "RESIDENTIEL", "BUILDING_TYPE_STATUS": "STANDARDIZED"}], [Point(0, 0)]),
        "CABLE": _frame([{"TYPE_CABLE": "TRANSPORT", "CABLE_ROLE_STATUS": "DERIVED", "CAPACITY_STATUS": "SOURCE"}], [LineString([(0, 0), (1, 1)])]),
        "INFRASTRUCTURE": _frame([{"FACILITY_ROLE": "CARRIER", "FACILITY_ROLE_STATUS": "DERIVED", "TYPE": "UNDERGROUND"}], [LineString([(0, 0), (1, 1)])]),
        "ZPM": _frame([{"BOUNDARY_STATUS": "GIS_VERIFIED", "BOUNDARY_REVIEW_STATUS": "VERIFIED"}], [Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])]),
        "ZNRO": _frame([{"TYPE": "ZNRO"}], [Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])]),
    }
    checks = validator.validate_seven_layer_classification(frames)
    assert checks["aga_ptech_and_znro_remain_empty"] is False
    assert checks["imb_unsupported_business_fields_remain_null"] is False
    assert checks["infrastructure_carrier_not_overclassified"] is False


def test_qgz_contract_requires_relative_official_gpkg_and_all_layer_markers():
    sources = "".join(
        f"<datasource>../gpkg/aga.gpkg|layername={layer}</datasource>"
        for layer in validator.EXPECTED
    )
    counted_layers = "".join(
        f'<layer-tree-layer name="{layer}"><customproperties><Option type="Map">'
        '<Option name="showFeatureCount" type="bool" value="true" />'
        "</Option></customproperties></layer-tree-layer>"
        for layer in validator.EXPECTED
    )
    xml = f"""
    <qgis>
      {sources}
      <layer-tree-group>{counted_layers}</layer-tree-group>
      <marker>PBO_IMMEUBLE Unknown installation MODE_POSE STATUT</marker>
      <marker>Root site / PM TYPE Transport Distribution Raccordement Unknown cable role TYPE_CABLE CAPACITE ORIGINE EXTREMITE</marker>
      <marker>1 FO 24 FO 48 FO 64 FO 144 FO 288 FO</marker>
      <marker>Carrier — installation type pending Unknown infrastructure</marker>
      <marker>ZPM / PM service area STATUT 1.35</marker>
      <marker>Appui (Poteau) Chambre Ancrage Façade Immeuble Autre Inconnu</marker>
      <marker>ZNRO / NRO service area — planned ZNRO / NRO service area — status pending</marker>
    </qgis>
    """
    checks = validator.validate_qgz_contract(xml)
    assert checks.get("qgz_business_feature_counts") is True
    assert checks.get("qgz_official_gpkg_layers") is True
    assert checks.get("qgz_official_field_names") is True
    assert all(checks.values())
    invalid = validator.validate_qgz_contract(
        xml.replace("../gpkg/aga.gpkg", "D:/absolute/aga.gpkg")
        .replace("ORIGINE", "From Asset")
    )
    assert invalid["qgz_relative_paths"] is False
    assert invalid["qgz_official_field_names"] is False
    missing_count = validator.validate_qgz_contract(
        xml.replace('name="ZNRO"', 'name="ZNRO_NO_COUNT"', 1)
    )
    assert missing_count.get("qgz_business_feature_counts") is False


def test_qgz_business_views_require_role_first_exact_capacity_and_empty_layer_catalogs():
    xml = """
    <qgis>
      <marker>
        Transport Distribution Raccordement Unknown cable role
        1 FO 24 FO 48 FO 64 FO 144 FO 288 FO TYPE_CABLE CAPACITE
        Carrier — installation type pending Unknown infrastructure
        ZPM / PM service area fill_opacity=0.18 outline_width=1.35
        Appui (Poteau) Chambre Ancrage Façade Immeuble Autre Inconnu
        ZNRO / NRO service area — planned ZNRO / NRO service area — status pending
      </marker>
    </qgis>
    """
    checks = validator.validate_qgz_business_views(xml)
    assert all(checks.values())

    invalid = validator.validate_qgz_business_views(
        xml.replace("144 FO", "high capacity")
        .replace("Carrier — installation type pending", "Internal underground environment")
        .replace("ZNRO / NRO service area", "")
    )
    assert invalid["qgz_cable_exact_capacity"] is False
    assert invalid["qgz_no_capacity_buckets"] is False
    assert invalid["qgz_infrastructure_business_categories"] is False
    assert invalid["qgz_empty_layer_style_catalogs"] is False


def test_capacity_audit_qml_requires_complete_exact_capacity_catalog(tmp_path):
    qml = tmp_path / "CABLE_capacity_audit.qml"
    qml.write_text(
        "<qgis>1 FO 4 FO 8 FO 12 FO 16 FO 24 FO 48 FO 64 FO "
        "72 FO 96 FO 144 FO 288 FO Capacity unknown CAPACITE</qgis>",
        encoding="utf-8",
    )
    assert validator.validate_capacity_audit_qml(qml) is True
    qml.write_text("<qgis>48 FO 144 FO high capacity</qgis>", encoding="utf-8")
    assert validator.validate_capacity_audit_qml(qml) is False


def test_source_backed_aga_delivery_accepts_derived_imb_evidence_and_empty_znro(monkeypatch):
    root = "AGA-ALB-TR2"
    cable_geometry = LineString([(-9.5580, 30.4369), (-9.5575, 30.4371)])
    frames = {
        "SITE": _frame([{
            "CODE": root,
            "EQUIPMENT_TYPE": "FDT",
            "ORIGINAL_BUSINESS_LAYER": "BOITE",
            "ORIGINAL_ID": "Rack 01",
            "CLASSIFICATION_SOURCE": "AGA physical-plan root Rack 01/FDT-01",
            "TOPOLOGY_EVIDENCE": "SOURCE_CABLE_PORTS_TOUCH_FDT_FOOTPRINT",
            "TOPOLOGY_PORT_COUNT": 7,
            "TOPOLOGY_REPAIR": "COLLAPSE_MULTI_PORT_FOOTPRINT_TO_LOGICAL_SITE_POINT",
            "SITE_SOURCE_FOOTPRINT_WKT": Polygon([
                (-9.5581, 30.4368), (-9.5579, 30.4368),
                (-9.5579, 30.4370), (-9.5581, 30.4370),
            ]).wkt,
            "SITE_SOURCE_PORT_COUNT": 7,
            "SITE_SOURCE_PORTS": json.dumps([{"x": index, "y": 0} for index in range(7)]),
            "SITE_ROLE": "ROOT",
            "SITE_ROLE_STATUS": "DERIVED",
        }], [Point(-9.5580, 30.4369)]),
        "BOITE": _frame([{"CODE": "PBO-AGA-ALB-TR2-001", "TYPE": "PBO"}], [Point(-9.5575, 30.4371)]),
        "PTECH": _empty(),
        "IMB": _frame([
            {
                "CODE": f"AGA-ALB-TR2-BAT-{number:04d}",
                "HANDLE": f"I{number:02d}",
                "LABEL_SOURCE": "SOURCE_TEXT_IMM",
                "SEMANTIC_STATUS": "DERIVED_CANDIDATE",
                "BUILDING_FACE_EVIDENCE": "POLYGONIZED_SOURCE_BOUNDARY",
                "BUILDING_FOOTPRINT_WKT": Polygon([
                    (-9.5576, 30.4370), (-9.5574, 30.4370),
                    (-9.5574, 30.4372), (-9.5576, 30.4372),
                ]).wkt,
                "SERVICE_BOITE_SOURCE_HANDLE": "PBO-SOURCE-001",
                "BPE_CODE": "PBO-AGA-ALB-TR2-001",
                "TYPE_BATIMENT": "IMMEUBLE",
                "BUILDING_TYPE_STATUS": "STANDARDIZED",
                "TEXT_X": -9.0,
                "TEXT_Y": 30.0,
            }
            for number in range(1, 18)
        ], [Point(-9.5575, 30.4371) for _number in range(17)]),
        "CABLE": _frame([{
            "CODE": "CDI-AGA-ALB-TR2-0001", "ORIGINE": root,
            "EXTREMITE": "PBO-AGA-ALB-TR2-001", "REF_PM": root,
            "TYPE_CABLE": "DISTRIBUTION", "CABLE_ROLE_STATUS": "DERIVED",
            "CAPACITY_STATUS": "SOURCE",
        }], [cable_geometry]),
        "INFRASTRUCTURE": _frame([{
            "CODE": "INF-AGA-ALB-TR2-0001",
            "ENCLOSURE_EVIDENCE": "AGA_CONFIRMED_ENCASEMENT_20260822",
            "SEMANTIC_STATUS": "DERIVED_CONFIRMED_ENCASEMENT",
            "FACILITY_ROLE": "CARRIER", "FACILITY_ROLE_STATUS": "DERIVED",
        }], [cable_geometry]),
        "ZPM": _frame([{"CODE": root, "BOUNDARY_STATUS": "GIS_VERIFIED", "BOUNDARY_REVIEW_STATUS": "VERIFIED"}], [Polygon([
            (-9.559, 30.436), (-9.557, 30.436),
            (-9.557, 30.438), (-9.559, 30.438),
        ])]),
        "ZNRO": _empty(),
    }
    monkeypatch.setattr(validator.pyogrio, "list_layers", lambda _path: [(name, "") for name in frames])
    monkeypatch.setattr(validator.gpd, "read_file", lambda _path, layer: frames[layer])

    result = validator.validate(Path("aga.gpkg"))

    assert result["ready"] is True
    assert result["checks"]["source_backed_imb"] is True
    assert result["checks"]["znro_evidence_policy"] is True
    assert result["checks"]["rack_has_preserved_footprint_and_ports"] is True
    assert result["checks"]["site_is_point_and_connected"] is True
    assert result["checks"]["imb_colocated_with_service_boite"] is True
    assert result["verified_imb_sources"] == 17
    assert result["preserved_rack_port_links"] == 7

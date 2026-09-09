from __future__ import annotations

import json
from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import LineString, Point, Polygon

from scripts.validate_current_deliveries import (
    validate_fdt_source_ports,

    main as validate_current_deliveries,
    validate_indonesia_cable_frames,
    validate_indonesia_fat_cable_evidence,
    validate_indonesia_infrastructure_frames,
    validate_shared_field_convergence_frames,
    validate_zone_reference_frames,
)


def _shared_source_port_fixture():
    ports = [dict(cable_handle=h, endpoint=e, x=12.0, y=34.0)
             for h, e in [('H1', 'START'), ('H2', 'END'), ('H3', 'START')]]
    site = pd.Series({
        'SITE_SOURCE_PORTS': json.dumps(ports), 'SITE_SOURCE_PORT_COUNT': 3,
        'SITE_SOURCE_PORTS_WKT': 'MULTIPOINT ((12 34), (12 34), (12 34))',
    })
    cables = pd.DataFrame([{
        'HANDLE': f'assembled-{i}', 'SOURCE_CABLE_HANDLES': json.dumps([h]),
        'SOURCE_SITE_PORT_END': e, 'SOURCE_SITE_PORT': '[12, 34]',
    } for i, (h, e) in enumerate([('H1', 'START'), ('H2', 'END'),
                                  ('H3', 'START'), ('H3', 'START')])])
    expected = {'source_endpoint_identities': ['H1:START', 'H2:END', 'H3:START'],
                'unique_source_coordinates': 1, 'linked_cables': 4}
    return site, cables, expected


def test_fdt_validator_distinguishes_source_identity_coordinate_and_business_connection():
    site, cables, expected = _shared_source_port_fixture()
    result = validate_fdt_source_ports(site, cables, expected)
    assert result['source_endpoint_identities'] == 3
    assert result['unique_source_coordinates'] == 1
    assert result['linked_cables'] == 4


def test_fdt_preserves_unquoted_numeric_looking_cad_handle():
    site, cables, expected = _shared_source_port_fixture()
    ports = json.loads(site['SITE_SOURCE_PORTS'])
    ports[0]['cable_handle'] = '100713E2'
    site['SITE_SOURCE_PORTS'] = json.dumps(ports)
    expected['source_endpoint_identities'][0] = '100713E2:START'
    cables.loc[0, 'SOURCE_CABLE_HANDLES'] = None
    cables.loc[0, 'HANDLE'] = '100713E2'
    assert validate_fdt_source_ports(site, cables, expected)['source_endpoint_identities'] == 3


@pytest.mark.parametrize('mutation', [
    'missing_all', 'missing_one', 'duplicate', 'forged_handle', 'wrong_end',
    'bad_coordinate', 'missing_wkt', 'wrong_wkt', 'missing_cable_link',
    'wrong_cable_endpoint', 'wrong_cable_coordinate', 'wrong_count',
])
def test_fdt_validator_rejects_missing_or_forged_source_evidence(mutation):
    site, cables, expected = _shared_source_port_fixture()
    ports = json.loads(site['SITE_SOURCE_PORTS'])
    if mutation == 'missing_all':
        site = pd.Series(dtype=object)
    elif mutation == 'missing_one':
        ports.pop()
        site['SITE_SOURCE_PORT_COUNT'] = 2
    elif mutation == 'duplicate':
        ports[-1] = ports[0]
    elif mutation == 'forged_handle':
        ports[0]['cable_handle'] = 'fabricated'
    elif mutation == 'wrong_end':
        ports[0]['endpoint'] = 'END'
    elif mutation == 'bad_coordinate':
        ports[0]['x'] = float('nan')
    elif mutation == 'missing_wkt':
        site['SITE_SOURCE_PORTS_WKT'] = None
    elif mutation == 'wrong_wkt':
        site['SITE_SOURCE_PORTS_WKT'] = 'MULTIPOINT ((12 34))'
    elif mutation == 'missing_cable_link':
        cables.loc[0, 'SOURCE_CABLE_HANDLES'] = '["unrelated"]'
    elif mutation == 'wrong_cable_endpoint':
        cables.loc[0, 'SOURCE_SITE_PORT_END'] = 'END'
    elif mutation == 'wrong_cable_coordinate':
        cables.loc[0, 'SOURCE_SITE_PORT'] = '[12, 35]'
    elif mutation == 'wrong_count':
        site['SITE_SOURCE_PORT_COUNT'] = 4
    if mutation != 'missing_all':
        site['SITE_SOURCE_PORTS'] = json.dumps(ports)
    with pytest.raises(AssertionError, match='source'):
        validate_fdt_source_ports(site, cables, expected)

def test_delivery_validator_uses_explicit_candidate_root(tmp_path: Path) -> None:
    candidate = tmp_path / "candidate"
    candidate.mkdir()

    with pytest.raises(AssertionError) as error:
        validate_current_deliveries(candidate_root=candidate)

    assert str(candidate / "Morocco") in str(error.value)


def test_shared_delivery_validator_requires_material_and_late_infra_convergence() -> None:
    cable = pd.DataFrame([{
        "CODE": "CDI-X-0001", "CAPACITE": 48, "MODULO": 12,
        "TUBE_COUNT": 4, "STATUT": "EN PROJET", "TYPE_PROP": "CONSTRUCTION",
    }])
    infrastructure = pd.DataFrame([{
        "CODE": "INF-X-0001", "NOM": "INF-X-0001", "LONGUEUR": 10.0,
        "TYPE_LOG": "DISTRIBUTION",
    }])

    result = validate_shared_field_convergence_frames(
        "Synthetic", cable, infrastructure,
    )

    assert result == {
        "optical_material_complete": 1,
        "planned_property_complete": 1,
        "infrastructure_identity_length_role_complete": 1,
    }
    bad = cable.copy()
    bad.loc[0, "TUBE_COUNT"] = 2
    with pytest.raises(AssertionError, match="TUBE_COUNT"):
        validate_shared_field_convergence_frames(
            "Synthetic", bad, infrastructure,
        )


def test_delivery_regression_contract_is_complete_and_consistent():
    project = Path(__file__).resolve().parents[1]
    contract = json.loads(
        (project / "config" / "delivery_regression_contract.json").read_text(
            encoding="utf-8"
        )
    )

    assert contract["schema_version"] == 1
    assert contract["baseline_revision"] == "MODEL_SOURCE_WALK_20260909"
    assert contract["semantic_baseline"] == (
        "project/config/baselines/delivery_model_walk_20260909.json"
    )
    assert contract["layers"] == [
        "SITE",
        "BOITE",
        "PTECH",
        "IMB",
        "CABLE",
        "INFRASTRUCTURE",
        "ZPM",
        "ZNRO",
    ]
    for country, expected_total in (("Indonesia", 971), ("Morocco", 125)):
        profile = contract["countries"][country]
        assert set(profile["layer_counts"]) == set(contract["layers"])
        assert sum(profile["layer_counts"].values()) == expected_total
        assert profile["total_features"] == expected_total
    assert contract["countries"]["Indonesia"]["invariants"]["fdt_business_layer"] == "SITE"
    indonesia = contract["countries"]["Indonesia"]
    assert all(entry["linked_cables"] == 3 for entry in
               indonesia["invariants"]["fdt_source_evidence"].values())
    assert len(indonesia["invariants"]["model_walk_junctions"]) == 2
    assert indonesia["layer_counts"]["IMB"] == 682
    assert indonesia["layer_counts"]["CABLE"] == 43
    assert indonesia["layer_counts"]["INFRASTRUCTURE"] == 31
    assert indonesia["layer_counts"]["ZPM"] == 2
    assert indonesia["invariants"]["formal_optical_cable_count"] == 43
    assert indonesia["invariants"]["formal_cable_role_counts"] == {
        "DISTRIBUTION": 43,
    }
    assert indonesia["invariants"]["sling_wire_infrastructure_count"] == 25
    assert indonesia["invariants"]["derived_infrastructure_count"] == 6
    assert indonesia["invariants"]["infrastructure_both_ptech_endpoints"] == 31
    assert (
        indonesia["invariants"]["formal_cable_covered_by_derived_infrastructure"]
        == 43
    )
    assert indonesia["invariants"]["cable_review_counts"] == {
        "assembly": 0,
        "delivery": 0,
    }
    assert indonesia["invariants"]["fat_recorded_cable_exact"] == 43
    assert indonesia["invariants"]["fat_formal_cable_endpoint_exact"] == 43
    assert indonesia["invariants"]["optical_tail_colocated"] == 7
    assert indonesia["invariants"]["optical_route_node_colocated"] == 36
    assert indonesia["invariants"]["homepass_numeric_count"] == 679
    assert indonesia["invariants"]["homepass_named_count"] == 3
    assert indonesia["invariants"]["homepass_service_area_count"] == 43
    assert indonesia["invariants"]["homepass_service_boite_count"] == 43
    assert indonesia["invariants"]["homepass_bpe_code_count"] == 682
    assert (
        contract["countries"]["Morocco"]["invariants"]["fdt_business_layer"]
        == "SITE"
    )


def test_contract_rejects_known_conflicting_upstream_assumptions():
    project = Path(__file__).resolve().parents[1]
    contract = json.loads(
        (project / "config" / "delivery_regression_contract.json").read_text(
            encoding="utf-8"
        )
    )
    rejected = "\n".join(contract["rejected_upstream_assumptions"])

    assert "FDT/Rack" in rejected and "drawing-specific unique-root" in rejected
    assert "ZNRO" in rejected
    assert "IMM" in rejected and "unique building face" in rejected
    assert "Home Number" in rejected and "annotation-only" in rejected


def test_zone_reference_validator_accepts_two_fdt_service_zones_and_full_propagation():
    frames = {
        "ZNRO": gpd.GeoDataFrame(
            [{"CODE": "P", "REF_PLAQUE": "P", "REF_NRO": "N", "NB_PRISES": 5}],
            geometry=[Polygon([(0, 0), (10, 0), (10, 5), (0, 5)])], crs="EPSG:4326",
        ),
        "ZPM": gpd.GeoDataFrame([
            {"CODE": "FDT-01", "REF_PLAQUE": "P", "REF_NRO": "N", "REF_SRO": "FDT-01", "NB_PRISES": 2},
            {"CODE": "FDT-02", "REF_PLAQUE": "P", "REF_NRO": "N", "REF_SRO": "FDT-02", "NB_PRISES": 3},
        ], geometry=[
            Polygon([(0, 0), (5, 0), (5, 5), (0, 5)]),
            Polygon([(5, 0), (10, 0), (10, 5), (5, 5)]),
        ], crs="EPSG:4326"),
        "SITE": gpd.GeoDataFrame([
            {"CODE": "FDT-01", "REF_PLAQUE": "P", "REF_NRO": "N"},
            {"CODE": "FDT-02", "REF_PLAQUE": "P", "REF_NRO": "N"},
        ], geometry=[Point(1, 1), Point(9, 1)], crs="EPSG:4326"),
        "BOITE": gpd.GeoDataFrame([
            {"CODE": "B1", "REF_PLAQUE": "P", "REF_NRO": "N", "REF_PM": "FDT-01"},
        ], geometry=[Point(2, 2)], crs="EPSG:4326"),
        "CABLE": gpd.GeoDataFrame([
            {"CODE": "C1", "REF_PLAQUE": "P", "REF_NRO": "N", "REF_PM": "FDT-01"},
        ], geometry=[LineString([(1, 1), (2, 2)])], crs="EPSG:4326"),
        "IMB": gpd.GeoDataFrame([{"CODE": "H1", "REF_PLAQUE": "P"}], geometry=[Point(2, 3)], crs="EPSG:4326"),
        "PTECH": gpd.GeoDataFrame([{"CODE": "T1", "REF_PLAQUE": "P"}], geometry=[Point(3, 3)], crs="EPSG:4326"),
        "INFRASTRUCTURE": gpd.GeoDataFrame([{"CODE": "I1", "REF_PLAQUE": "P"}], geometry=[LineString([(1, 1), (3, 3)])], crs="EPSG:4326"),
    }

    result = validate_zone_reference_frames(frames, {
        "zpm_count": 2, "znro_count": 1, "zpm_one_per_fdt": True,
        "zpm_service_counts": {"FDT-01": 2, "FDT-02": 3},
        "zpm_partition_covers_znro": True,
    })

    assert result["zpm_codes"] == ["FDT-01", "FDT-02"]
    assert result["all_reference_fields_complete"] is True


def test_zone_reference_validator_rejects_an_empty_propagated_reference():
    frames = {
        "ZNRO": gpd.GeoDataFrame([{"CODE": "P", "REF_PLAQUE": "P", "REF_NRO": "N"}], geometry=[Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])]),
        "ZPM": gpd.GeoDataFrame([{"CODE": "FDT-01", "REF_PLAQUE": "P", "REF_NRO": "N", "REF_SRO": "FDT-01"}], geometry=[Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])]),
        "SITE": gpd.GeoDataFrame([{"CODE": "FDT-01", "REF_PLAQUE": "", "REF_NRO": "N"}], geometry=[Point(0.5, 0.5)]),
        "BOITE": gpd.GeoDataFrame(columns=["CODE", "REF_PLAQUE", "REF_NRO", "REF_PM", "geometry"], geometry="geometry"),
        "CABLE": gpd.GeoDataFrame(columns=["CODE", "REF_PLAQUE", "REF_NRO", "REF_PM", "geometry"], geometry="geometry"),
        "IMB": gpd.GeoDataFrame(columns=["CODE", "REF_PLAQUE", "geometry"], geometry="geometry"),
        "PTECH": gpd.GeoDataFrame(columns=["CODE", "REF_PLAQUE", "geometry"], geometry="geometry"),
        "INFRASTRUCTURE": gpd.GeoDataFrame(columns=["CODE", "REF_PLAQUE", "geometry"], geometry="geometry"),
    }

    with pytest.raises(AssertionError, match="SITE has empty REF_PLAQUE"):
        validate_zone_reference_frames(frames, {
            "zpm_count": 1, "znro_count": 1, "zpm_one_per_fdt": True,
        })


def test_indonesia_cable_validator_requires_formal_optical_assets_and_sling_in_infrastructure():
    cable = pd.DataFrame(
        [{
            "CODE": "CDI-IDN-GOR-DMPH-1.010.A01",
            "NOM": "CDI-IDN-GOR-DMPH-1.010.A01",
            "ORIGINE": "FDT-01",
            "EXTREMITE": "DMPH-1.010.A01",
            "TYPE_CABLE": "DISTRIBUTION",
            "REF_PM": "FDT-01",
            "CAPACITE": 48,
            "NB_FIBRE_UTIL": 0,
            "NB_FIBRE_DISP": 48,
            "SOURCE_CABLE_HANDLES": '["13546"]',
        }]
    )
    infrastructure = pd.DataFrame(
        [{
            "CODE": "INF-IDN-GOR-000001",
            "NOM": "INF-IDN-GOR-000001",
            "TYPE": "AERIEN",
            "SOURCE_SUBTYPE": "SLING_WIRE",
            "TOPOLOGY_ROLE": "PHYSICAL_SUPPORT",
        }]
    )
    site = pd.DataFrame([{"CODE": "FDT-01"}])
    boite = pd.DataFrame([{"CODE": "DMPH-1.010.A01"}])
    imb = pd.DataFrame(columns=["CODE"])
    expected = {
        "formal_optical_cable_count": 1,
        "formal_cable_role_counts": {"DISTRIBUTION": 1},
        "sling_wire_infrastructure_count": 1,
    }

    result = validate_indonesia_cable_frames(
        cable, infrastructure, site, boite, imb, expected
    )
    assert result["formal_optical_cable"] == 1
    assert result["sling_wire_infrastructure"] == 1

    bad = cable.copy()
    bad.loc[0, "REF_PM"] = "DMPH-1.010"
    with pytest.raises(AssertionError, match="REF_PM"):
        validate_indonesia_cable_frames(
            bad, infrastructure, site, boite, imb, expected
        )


def test_indonesia_fat_cable_validator_includes_review_quarantine_evidence():
    boite = pd.DataFrame([
        {
            "CODE": "DMPH-1.010.A01",
            "TYPE": "FAT",
            "CONNECTED_CABLE_HANDLE": "route-formal",
            "MOUNT_CABLE_STATUS": "",
            "MOUNT_CABLE_EVIDENCE": "",
            "geometry": Point(0, 0),
        },
        {
            "CODE": "DMPH-1.010.C01",
            "TYPE": "FAT",
            "CONNECTED_CABLE_HANDLE": "route-review",
            "MOUNT_CABLE_STATUS": "EVIDENCED_TAIL_COLOCATED",
            "MOUNT_CABLE_EVIDENCE": "CONNECTED_CABLE_HANDLE_AND_UNIQUE_ENDPOINT",
            "geometry": Point(10, 0),
        },
    ])
    cable = pd.DataFrame([
        {
            "SOURCE_CABLE_HANDLES": '["route-formal"]',
            "geometry": LineString([(0, 0), (5, 0)]),
        }
    ])
    assembly_review = pd.DataFrame([
        {
            "SOURCE_CABLE_HANDLES": '["route-review"]',
            "geometry": LineString([(10, 0), (15, 0)]),
        }
    ])
    delivery_review = pd.DataFrame(columns=["SOURCE_CABLE_HANDLES", "geometry"])
    expected = {
        "fat_count": 2,
        "fat_recorded_cable_exact": 2,
        "optical_tail_colocated": 1,
    }

    result = validate_indonesia_fat_cable_evidence(
        boite, cable, assembly_review, delivery_review, expected
    )
    assert result == {
        "fat_recorded_cable_exact": 2,
        "optical_tail_colocated": 1,
    }

    detached = assembly_review.copy()
    detached.at[0, "geometry"] = LineString([(10, 1), (15, 1)])
    with pytest.raises(AssertionError, match="recorded optical cable"):
        validate_indonesia_fat_cable_evidence(
            boite, cable, detached, delivery_review, expected
        )


def test_indonesia_infrastructure_validator_rejects_an_exposed_cable_tail():
    infrastructure = gpd.GeoDataFrame([
        {
            "CODE": "INF-IDN-GOR-000001",
            "ORIGINE": "P-01",
            "EXTREMITE": "P-02",
            "SEMANTIC_STATUS": "DERIVED_FROM_CABLE",
            "geometry": LineString([(0, 0), (10, 0)]),
        },
    ], geometry="geometry", crs=3857)
    ptech = gpd.GeoDataFrame([
        {"CODE": "P-01", "geometry": Point(0, 0)},
        {"CODE": "P-02", "geometry": Point(10, 0)},
    ], geometry="geometry", crs=3857)
    cable = gpd.GeoDataFrame([
        {"geometry": LineString([(0, 0), (10, 0)])},
    ], geometry="geometry", crs=3857)
    expected = {
        "derived_infrastructure_count": 1,
        "infrastructure_both_ptech_endpoints": 1,
        "formal_cable_covered_by_derived_infrastructure": 1,
    }

    result = validate_indonesia_infrastructure_frames(
        infrastructure, ptech, cable, expected,
    )
    assert result["both_ptech_endpoints"] == 1
    assert result["formal_cable_covered"] == 1

    exposed = cable.copy()
    exposed.at[0, "geometry"] = LineString([(0, 0), (10.2, 0)])
    with pytest.raises(AssertionError, match="continuously covered"):
        validate_indonesia_infrastructure_frames(
            infrastructure, ptech, exposed, expected,
        )


def test_final_business_qml_uses_standard_field_names_without_display_aliases():
    """两国正式 QML/QGZ 都必须显示标准字段名，不得继承英文别名。"""
    project = Path(__file__).resolve().parents[1]
    final_root = project / "data" / "output" / "final"
    if not any((final_root / country / "Shape").exists() for country in ("Morocco", "Indonesia")):
        pytest.skip("Optional generated delivery regression: rebuild both country deliveries first")
    business_layers = {
        "SITE", "BOITE", "PTECH", "IMB", "CABLE",
        "INFRASTRUCTURE", "ZPM", "ZNRO",
    }
    nonempty_aliases = []
    for country in ("Morocco", "Indonesia"):
        shape_dir = project / "data" / "output" / "final" / country / "Shape"
        qml_paths = sorted(shape_dir.glob("*.qml"))
        assert {path.stem for path in qml_paths} == business_layers

        for qml_path in qml_paths:
            root = ET.parse(qml_path).getroot()
            for alias in root.findall(".//aliases/alias"):
                if (alias.get("name") or "").strip():
                    nonempty_aliases.append(
                        (country, "QML", qml_path.stem,
                         alias.get("field"), alias.get("name"))
                    )

        qgz_paths = sorted(shape_dir.glob("*.qgz"))
        assert len(qgz_paths) == 1
        with zipfile.ZipFile(qgz_paths[0]) as archive:
            qgs_names = [name for name in archive.namelist() if name.endswith(".qgs")]
            assert len(qgs_names) == 1
            root = ET.fromstring(archive.read(qgs_names[0]))
        for maplayer in root.findall(".//projectlayers/maplayer"):
            layer_name = (maplayer.findtext("layername") or "").strip()
            if layer_name not in business_layers:
                continue
            for alias in maplayer.findall(".//aliases/alias"):
                if (alias.get("name") or "").strip():
                    nonempty_aliases.append(
                        (country, "QGZ", layer_name,
                         alias.get("field"), alias.get("name"))
                    )

    assert nonempty_aliases == []

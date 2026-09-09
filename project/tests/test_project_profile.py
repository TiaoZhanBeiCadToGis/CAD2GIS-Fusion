from pathlib import Path

import pytest
from openpyxl import Workbook
from shapely.geometry import LineString, Point, Polygon

from cad2gis.exceptions import ProjectProfileError
from cad2gis.models import GISFeature
from cad2gis.project_profile import (
    CodeRule, ConstantRule, ProjectProfile, apply_project_profile,
    load_project_profile,
)
from cad2gis.field_evidence import evidence_for


def test_final_field_summary_counts_late_objects_without_rewriting_assignment_history():
    from cad2gis.project_profile import refresh_field_fill_summary
    from fusion_test_helpers import feature

    features = [
        feature("ZPM", "ROOT-1", Polygon([(0, 0), (1, 0), (1, 1), (0, 0)]), {"CODE": "FDT-01"}),
        feature("ZPM", "ROOT-2", Polygon([(1, 0), (2, 0), (2, 1), (1, 0)]), {"CODE": "FDT-02"}),
        feature("IMB", "SCHOOL", Point(0, 0), {"NOM": "School"}),
    ]
    report = {"formal_feature_count": 2, "assigned_code_count": 1, "unassigned_code_count": 1}
    refresh_field_fill_summary(features, report)
    refresh_field_fill_summary(features, report)
    assert report["formal_feature_count"] == 3
    assert report["assigned_code_count"] == 2
    assert report["unassigned_code_count"] == 1
    assert report["code_assignment_record_count"] == 1
    assert sum(row["features"] for row in report["field_null_summary"].values()) == 3


HEADERS = {
    "01_项目参数": ("PARAMETER", "VALUE", "REQUIRED", "SOURCE", "STATUS", "NOTES"),
    "02_CODE规则": (
        "RULE_ID", "LAYER", "CONDITION_FIELD", "CONDITION_VALUE", "PREFIX",
        "PROJECT_SEGMENT", "SEQUENCE_WIDTH", "START_NUMBER", "TEMPLATE",
        "ENABLED", "STATUS", "SOURCE",
    ),
    "03_字段常量": (
        "RULE_ID", "LAYER", "FIELD", "VALUE", "CONDITION_FIELD",
        "CONDITION_VALUE", "STATUS", "SOURCE", "NOTES",
    ),
    "04_对象覆盖": (
        "SOURCE_HANDLE", "LAYER", "FIELD", "VALUE", "STATUS", "SOURCE", "NOTES",
    ),
    "05_值域映射": (
        "LAYER", "FIELD", "RAW_VALUE", "STANDARD_VALUE", "STATUS", "SOURCE", "NOTES",
    ),
}


def _workbook(path: Path, rows=None):
    wb = Workbook()
    wb.remove(wb.active)
    rows = rows or {}
    for name, headers in HEADERS.items():
        ws = wb.create_sheet(name)
        ws.append(headers)
        for row in rows.get(name, []):
            ws.append(row)
    wb.save(path)


def _box(handle, x=500000, code=None):
    props = {"TYPE": "PBO", "SOURCE_HANDLE": handle}
    if code:
        props["CODE"] = code
    return GISFeature(
        handle=handle, feature_type="BOITE", standard_code="4103011",
        layer="BOITE", source_file="aga.dxf", geometry=Point(x, 3700000),
        fixed_props=props, instance_id=code,
    )


def test_loader_only_activates_confirmed_rows(tmp_path):
    path = tmp_path / "profile.xlsx"
    _workbook(path, {
        "01_项目参数": [
            ("PROJECT_CODE", "AGA", "是", "MANUAL", "CONFIRMED", ""),
            ("CITY", "Casablanca", "否", "MANUAL", "PENDING", ""),
        ],
        "02_CODE规则": [
            ("BOX-PBO", "BOITE", "TYPE", "PBO", "PBO", "$PROJECT_CODE", 4, 1,
             "{PREFIX}-{PROJECT_SEGMENT}-{SEQ}", "是", "CONFIRMED", "团队确认"),
        ],
    })
    profile = load_project_profile(str(path))
    assert profile.parameters == {"PROJECT_CODE": "AGA"}
    assert len(profile.code_rules) == 1
    assert profile.ignored_rows == [{"sheet": "01_项目参数", "row": 3, "status": "PENDING"}]


def test_duplicate_physical_codes_still_fail_with_source_handles():
    features = [_box("PHYSICAL-A", code="DMPH-1.010.A09"),
                _box("PHYSICAL-B", x=500010, code="DMPH-1.010.A09")]
    with pytest.raises(ProjectProfileError) as error:
        apply_project_profile(features, None, {}, 3857)
    message = str(error.value)
    assert all(value in message for value in (
        "DMPH-1.010.A09", "BOITE", "PHYSICAL-A", "PHYSICAL-B",
    ))


def test_loader_rejects_project_constant_for_object_specific_field(tmp_path):
    path = tmp_path / "bad.xlsx"
    _workbook(path, {
        "03_字段常量": [
            ("BAD", "PTECH", "HAUTEUR_APPUI", 8, "", "", "CONFIRMED", "GOLDEN", ""),
        ],
    })
    with pytest.raises(ProjectProfileError, match="不允许来源 PROJECT"):
        load_project_profile(str(path))


def test_stable_codes_preserve_source_and_manifest_assignments():
    profile = ProjectProfile(
        source_path="profile.xlsx", parameters={"PROJECT_CODE": "AGA", "LENGTH_EPSG": 26192},
        code_rules=[CodeRule(
            "BOX-PBO", "BOITE", "TYPE", "PBO", "PBO", "$PROJECT_CODE",
            4, 1, "{PREFIX}-{PROJECT_SEGMENT}-{SEQ}",
        )],
        constants=[ConstantRule("REF", "BOITE", "REF_PLAQUE", "AGA-PLAQUE")],
    )
    first = [_box("B"), _box("A", code="PBO-SOURCE-99")]
    manifest1, report1 = apply_project_profile(first, profile, {}, 26192)
    assert {item.fixed_props["CODE"] for item in first} == {"PBO-AGA-0001", "PBO-SOURCE-99"}
    assert all(item.fixed_props["REF_PLAQUE"] == "AGA-PLAQUE" for item in first)
    assert all(-180 <= item.fixed_props["X"] <= 180 for item in first)
    assert report1["assigned_code_count"] == 2

    frozen = {item.stable_key: item for item in manifest1}
    second = [_box("C", 500002), _box("B"), _box("A", code="PBO-SOURCE-99")]
    manifest2, _ = apply_project_profile(second, profile, frozen, 26192)
    codes = {item.handle: item.fixed_props["CODE"] for item in second}
    assert codes == {"C": "PBO-AGA-0002", "B": "PBO-AGA-0001", "A": "PBO-SOURCE-99"}
    assert len(manifest2) == 3


def test_safe_mode_does_not_generate_code():
    feature = _box("A")
    manifest, report = apply_project_profile([feature], None, {}, 26192)
    assert manifest == []
    assert "CODE" not in feature.fixed_props
    assert feature.fixed_props["CODE_CANDIDATE"].startswith("BOI-CAND-")
    assert feature.fixed_props["CODE_STATUS"] == "UNCONFIRMED_CANDIDATE"
    assert report["unassigned_code_count"] == 1


def test_same_project_zone_code_is_legal_when_scoped_to_different_layers():
    features = [
        GISFeature(
            handle="zpm", feature_type="ZPM", standard_code="4304011",
            layer="ZPM", source_file="x.dxf",
            geometry=Polygon([(0, 0), (1, 0), (1, 1), (0, 1)]),
            fixed_props={"CODE": "IDN-GOR"}, instance_id="IDN-GOR",
        ),
        GISFeature(
            handle="znro", feature_type="ZNRO", standard_code="4305011",
            layer="ZNRO", source_file="x.dxf",
            geometry=Polygon([(0, 0), (1, 0), (1, 1), (0, 1)]),
            fixed_props={"CODE": "IDN-GOR"}, instance_id="IDN-GOR",
        ),
    ]
    manifest, report = apply_project_profile(features, None, {}, 4326)
    assert len(manifest) == 2
    assert report["assigned_code_count"] == 2


def test_geographic_line_length_is_filled_geodesically():
    cable = GISFeature(
        handle="cable", feature_type="CABLE", standard_code="4203011",
        layer="CABLE", source_file="x.dxf",
        geometry=LineString([(0, 0), (0, 0.001)]), fixed_props={},
    )
    apply_project_profile([cable], None, {}, 4326)
    assert 110.0 < cable.fixed_props["LONGUEUR"] < 111.0
    assert cable.fixed_props["LENGTH_SOURCE"] == "GEODESIC_WGS84"
    assert cable.fixed_props["NOM_CANDIDATE"] == cable.fixed_props["CODE_CANDIDATE"]


def test_provisional_zone_codes_create_membership_candidates_not_formal_refs():
    zone_geometry = Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])
    zpm = GISFeature(
        handle="zpm", feature_type="ZPM", standard_code="4304011",
        layer="ZPM", source_file="x.dxf", geometry=zone_geometry,
        fixed_props={"CODE": "IDN-GOR", "CODE_STATUS": "PENDING_BUSINESS_CONFIRMATION"},
    )
    znro = GISFeature(
        handle="znro", feature_type="ZNRO", standard_code="4305011",
        layer="ZNRO", source_file="x.dxf", geometry=zone_geometry,
        fixed_props={"CODE": "IDN-GOR", "CODE_STATUS": "PENDING_BUSINESS_CONFIRMATION"},
    )
    box = _box("B", x=5)
    box.geometry = Point(5, 5)
    apply_project_profile([zpm, znro, box], None, {}, 4326)
    assert "REF_PM" not in box.fixed_props and "REF_NRO" not in box.fixed_props
    assert box.fixed_props["REF_PM_CANDIDATE"] == "IDN-GOR"
    assert box.fixed_props["REF_NRO_CANDIDATE"] == "IDN-GOR"
    assert box.fixed_props["ZONE_MEMBERSHIP_STATUS"] == "PROVISIONAL_GEOMETRY_COVERAGE"


def test_safe_mode_preserves_confirmed_dotted_operator_identifier():
    feature = _box("A", code="EXT.MR.MF.LBB.S02.P057")
    manifest, report = apply_project_profile([feature], None, {}, 3857)
    assert feature.fixed_props["CODE"] == "EXT.MR.MF.LBB.S02.P057"
    assert feature.instance_id == "EXT.MR.MF.LBB.S02.P057"
    assert len(manifest) == 1
    assert report["assigned_code_count"] == 1


def test_empty_nom_is_filled_from_confirmed_code_without_a_profile_rule():
    cable = GISFeature(
        handle="C1", feature_type="CABLE", standard_code="4203011",
        layer="CABLE", source_file="aga.dxf",
        geometry=LineString([(0, 0), (1, 0)]),
        fixed_props={"CODE": "CDI-SOURCE-01"}, instance_id="CDI-SOURCE-01",
    )
    apply_project_profile([cable], None, {}, 26192)
    assert cable.fixed_props["NOM"] == "CDI-SOURCE-01"
    assert cable.fixed_props["NOM_STATUS"] == "CODE_FALLBACK"


def test_source_nom_is_preserved_when_it_already_exists():
    cable = GISFeature(
        handle="C1", feature_type="CABLE", standard_code="4203011",
        layer="CABLE", source_file="aga.dxf",
        geometry=LineString([(0, 0), (1, 0)]),
        fixed_props={"CODE": "CDI-SOURCE-01", "NOM": "Terrain cable 01"},
        instance_id="CDI-SOURCE-01",
    )
    apply_project_profile([cable], None, {}, 26192)
    assert cable.fixed_props["NOM"] == "Terrain cable 01"


def test_safe_mode_preserves_verified_handle_topology_without_inventing_code():
    fdt = GISFeature(
        handle="129BD", feature_type="BOITE", standard_code="4103011",
        layer="BOITE", source_file="idn.dxf", geometry=Point(0, 0),
        fixed_props={"TYPE": "FDT", "SOURCE_HANDLE": "129BD"},
    )
    cable = GISFeature(
        handle="13549", feature_type="CABLE", standard_code="4203011",
        layer="CABLE", source_file="idn.dxf",
        geometry=LineString([(0, 0), (1, 0)]),
        fixed_props={"ORIGINE": "HANDLE:129BD"},
    )
    apply_project_profile([fdt, cable], None, {}, 3857)
    assert "CODE" not in fdt.fixed_props
    assert cable.fixed_props["ORIGINE"] == "HANDLE:129BD"


def test_project_profile_reserves_multi_root_topology_derived_cable_code():
    root = GISFeature(
        handle="ROOT", feature_type="SITE", standard_code="4102011",
        layer="SITE", source_file="idn.dxf", geometry=Point(0, 0),
        fixed_props={"CODE": "FDT-01", "TYPE": "FDT"}, instance_id="FDT-01",
    )
    fat = GISFeature(
        handle="FAT", feature_type="BOITE", standard_code="4103011",
        layer="BOITE", source_file="idn.dxf", geometry=Point(10, 0),
        fixed_props={"CODE": "DMPH-1.010.A01", "TYPE": "FAT"},
        instance_id="DMPH-1.010.A01",
    )
    cable = GISFeature(
        handle="ASM", feature_type="CABLE", standard_code="4203011",
        layer="CABLE", source_file="idn.dxf",
        geometry=LineString([(0, 0), (10, 0)]),
        fixed_props={
            "ASSEMBLY_RULE_ID": "DEVICE_TO_DEVICE_PATH_V1",
            "ENDPOINT_A_HANDLE": "ROOT",
            "ENDPOINT_B_HANDLE": "FAT",
        },
    )
    delivery = {
        "strategy": "multi_root_downstream_code",
        "project_code": "IDN-GOR",
        "root_bindings": {"DMPH-1.010": "FDT-01"},
        "role_prefixes": {
            "TRANSPORT": "CTR", "DISTRIBUTION": "CDI", "RACCORDEMENT": "CDR",
        },
    }

    manifest, report = apply_project_profile(
        [root, fat, cable], None, {}, 3857,
        cable_delivery_config=delivery,
    )

    assert cable.fixed_props["CODE"] == "CDI-IDN-GOR-DMPH-1.010.A01"
    assert cable.fixed_props["ORIGINE"] == "FDT-01"
    assert cable.fixed_props["EXTREMITE"] == "DMPH-1.010.A01"
    assert cable.fixed_props["TYPE_CABLE"] == "DISTRIBUTION"
    assert any(item.code == cable.fixed_props["CODE"] for item in manifest)
    assert report["multi_root_cable_finalization"]["assigned_assets"] == 1


def test_project_profile_runs_scoped_infrastructure_finalizer_before_manifest() -> None:
    infra = GISFeature(
        handle="SLING-01", feature_type="INFRASTRUCTURE", standard_code="4204011",
        layer="INFRASTRUCTURE", source_file="idn.dxf",
        geometry=LineString([(0, 0), (10, 0)]),
        fixed_props={"SOURCE_HANDLE": "SLING-01", "TYPE": "AERIEN"},
    )
    config = {
        "enabled": True,
        "project_code": "IDN-GOR",
        "code_prefix": "INF",
        "code_template": "{PREFIX}-{PROJECT_CODE}-{SEQ}",
        "sequence_width": 6,
    }

    manifest, report = apply_project_profile(
        [infra], None, {}, 3857, infrastructure_delivery_config=config,
    )

    assert infra.fixed_props["CODE"] == "INF-IDN-GOR-000001"
    assert infra.fixed_props["NOM"] == "INF-IDN-GOR-000001"
    assert manifest[0].rule_id == "STABLE_INFRASTRUCTURE_IDENTITY"
    assert report["infrastructure_finalization"]["assigned_codes"] == 1


def test_project_profile_applies_status_then_planned_fibre_defaults_and_gate() -> None:
    root = GISFeature(
        handle="ROOT", feature_type="SITE", standard_code="4102011",
        layer="SITE", source_file="idn.dxf", geometry=Point(0, 0),
        fixed_props={"CODE": "FDT-01", "TYPE": "FDT"}, instance_id="FDT-01",
    )
    fat = GISFeature(
        handle="FAT", feature_type="BOITE", standard_code="4103011",
        layer="BOITE", source_file="idn.dxf", geometry=Point(10, 0),
        fixed_props={"CODE": "DMPH-1.010.A01", "TYPE": "FAT"},
        instance_id="DMPH-1.010.A01",
    )
    cable = GISFeature(
        handle="C1", feature_type="CABLE", standard_code="4203011",
        layer="CABLE", source_file="idn.dxf",
        geometry=LineString([(0, 0), (10, 0)]),
        fixed_props={
            "ASSEMBLY_RULE_ID": "DEVICE_TO_DEVICE_PATH_V1",
            "ENDPOINT_A_HANDLE": "ROOT", "ENDPOINT_B_HANDLE": "FAT",
            "CAPACITE": 48, "SOURCE_CABLE_HANDLES": '["SRC-C1"]',
        },
    )
    cable_config = {
        "strategy": "multi_root_downstream_code", "project_code": "IDN-GOR",
        "root_bindings": {"DMPH-1.010": "FDT-01"},
        "role_prefixes": {"DISTRIBUTION": "CDI"},
        "fibre_module_size": 12,
        "fibre_module_decision_source": "HUMAN_REVIEW_20260902",
    }
    status_config = {
        "enabled": True, "drawing_context": "PLANNING_DESIGN",
        "design_default": "EN PROJET",
        "default_layers": ["SITE", "BOITE", "CABLE"],
    }

    _, report = apply_project_profile(
        [root, fat, cable], None, {}, 3857,
        cable_delivery_config=cable_config,
        status_inference_config=status_config,
    )

    assert cable.fixed_props["STATUT"] == "EN PROJET"
    assert cable.fixed_props["NB_FIBRE_UTIL"] == 0
    assert cable.fixed_props["NB_FIBRE_DISP"] == 48
    assert evidence_for(cable, "NB_FIBRE_DISP").evidence_level == "PROFILE_DEFAULT"
    assert report["field_evidence_validation"]["invalid"] == []


def test_zpm_ref_sro_and_ref_pm_are_synchronized_aliases():
    zone = GISFeature(
        handle="Z1", feature_type="ZPM", standard_code="4304011",
        layer="ZPM", source_file="aga.dxf",
        geometry=Polygon([(0, 0), (1, 0), (1, 1), (0, 1)]),
        fixed_props={"REF_SRO": "PM-001"},
    )
    apply_project_profile([zone], None, {}, 26192)
    assert zone.fixed_props["REF_SRO"] == "PM-001"
    assert zone.fixed_props["REF_PM"] == "PM-001"

    zone.fixed_props["REF_PM"] = "PM-OTHER"
    with pytest.raises(ProjectProfileError, match="REF_SRO=.*与 REF_PM=.*冲突"):
        apply_project_profile([zone], None, {}, 26192)

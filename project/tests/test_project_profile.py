from pathlib import Path

import pytest
from openpyxl import Workbook
from shapely.geometry import LineString, Point, Polygon

from cad2gis.exceptions import ProjectProfileError
from cad2gis.models import GISFeature
from cad2gis.project_profile import (
    CodeRule, ConstantRule, ProjectProfile, apply_project_profile,
    load_project_profile, resolve_delivery_basename,
)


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
    "13_对象分类覆盖": (
        "SOURCE_HANDLE", "CURRENT_LAYER", "TARGET_LAYER", "TARGET_TYPE",
        "STATUS", "SOURCE", "NOTES",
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


def test_loader_only_activates_confirmed_classification_overrides(tmp_path):
    path = tmp_path / "classification.xlsx"
    _workbook(path, {
        "13_对象分类覆盖": [
            ("FDT1", "BOITE", "SITE", "", "CONFIRMED", "GIS", "唯一根节点"),
            ("FAT2", "BOITE", "SITE", "", "PENDING", "GIS", "普通 FAT 待确认"),
        ],
    })

    profile = load_project_profile(str(path))

    assert len(profile.classification_overrides) == 1
    assert profile.classification_overrides[0].source_handle == "FDT1"
    assert profile.classification_overrides[0].target_layer == "SITE"
    assert {item["sheet"] for item in profile.ignored_rows} == {"13_对象分类覆盖"}


def test_confirmed_classification_override_preserves_footprint_and_runs_site_override(tmp_path):
    path = tmp_path / "classification.xlsx"
    _workbook(path, {
        "04_对象覆盖": [
            ("FDT1", "SITE", "CODE", "AGA-ALB-TR2", "CONFIRMED", "MANUAL", "内部暂行根节点 CODE"),
        ],
        "13_对象分类覆盖": [
            ("FDT1", "BOITE", "SITE", "", "CONFIRMED", "GIS", "唯一根节点；保留七端口"),
        ],
    })
    profile = load_project_profile(str(path))
    footprint = Polygon([(0, 0), (2, 0), (2, 1), (0, 1)])
    feature = GISFeature(
        handle="FDT1", feature_type="BOITE", standard_code="4103011",
        layer="BOITE", source_file="aga.dxf", geometry=footprint,
        fixed_props={
            "SOURCE_HANDLE": "FDT1", "TYPE": "FDT", "CODE": "FDT-01",
            "EQUIPMENT_PORT_COUNT": 7, "FDT_FOOTPRINT_WKT": footprint.wkt,
        }, instance_id="FDT-01",
    )

    manifest, report = apply_project_profile([feature], profile, {}, 26192)

    assert feature.standard_code == "4102011"
    assert feature.feature_type == "SITE"
    assert feature.layer == "SITE"
    assert feature.geometry.equals(footprint)
    assert feature.fixed_props["CODE"] == "AGA-ALB-TR2"
    assert feature.fixed_props["ORIGINAL_STANDARD_CODE"] == "4103011"
    assert feature.fixed_props["ORIGINAL_BUSINESS_LAYER"] == "BOITE"
    assert feature.fixed_props["ORIGINAL_TYPE"] == "FDT"
    assert feature.fixed_props["ORIGINAL_ID"] == "FDT-01"
    assert feature.fixed_props["EQUIPMENT_TYPE"] == "FDT"
    assert "TYPE" not in feature.fixed_props
    assert feature.fixed_props["EQUIPMENT_PORT_COUNT"] == 7
    assert feature.fixed_props["FDT_FOOTPRINT_WKT"] == footprint.wkt
    assert manifest[0].layer == "SITE"
    assert any(event["rule_id"] == "CLASSIFICATION_OVERRIDE" for event in report["events"])


def test_classification_override_rejects_non_point_business_geometry(tmp_path):
    path = tmp_path / "classification.xlsx"
    _workbook(path, {
        "13_对象分类覆盖": [
            ("C1", "CABLE", "SITE", "", "CONFIRMED", "GIS", "非法测试"),
        ],
    })
    profile = load_project_profile(str(path))
    cable = GISFeature(
        handle="C1", feature_type="CABLE", standard_code="4203011",
        layer="CABLE", source_file="aga.dxf",
        geometry=LineString([(0, 0), (1, 0)]),
        fixed_props={"SOURCE_HANDLE": "C1"},
    )

    with pytest.raises(ProjectProfileError, match="几何类型不兼容"):
        apply_project_profile([cable], profile, {}, 26192)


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
    assert report["unassigned_code_count"] == 1


def test_nom_equals_code_only_when_confirmed_rule_exists():
    cable = GISFeature(
        handle="C1", feature_type="CABLE", standard_code="4203011",
        layer="CABLE", source_file="aga.dxf",
        geometry=LineString([(0, 0), (1, 0)]),
        fixed_props={"CODE": "CDI-SOURCE-01"}, instance_id="CDI-SOURCE-01",
    )
    apply_project_profile([cable], None, {}, 26192)
    assert "NOM" not in cable.fixed_props
    profile = ProjectProfile(
        source_path="profile.xlsx",
        constants=[ConstantRule("CABLE-NOM", "CABLE", "NOM", "$CODE")],
    )
    apply_project_profile([cable], profile, {}, 26192)
    assert cable.fixed_props["NOM"] == "CDI-SOURCE-01"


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


def test_confirmed_project_code_controls_delivery_basename():
    profile = ProjectProfile(
        source_path="profile.xlsx",
        parameters={"PROJECT_CODE": "AGA-ALB-TR2"},
    )

    assert resolve_delivery_basename(
        profile, "D:/drawings/AGA-Al Baraka TR2-含坐标系.dwg",
    ) == "AGA-ALB-TR2"


def test_delivery_basename_falls_back_to_source_stem_without_project_code():
    assert resolve_delivery_basename(
        ProjectProfile(source_path=""), "D:/drawings/source-plan.dwg",
    ) == "source-plan"


def test_delivery_basename_rejects_path_characters_in_project_code():
    profile = ProjectProfile(
        source_path="profile.xlsx",
        parameters={"PROJECT_CODE": "AGA/ALB"},
    )

    with pytest.raises(ProjectProfileError, match="PROJECT_CODE.*文件名"):
        resolve_delivery_basename(profile, "D:/drawings/source-plan.dwg")

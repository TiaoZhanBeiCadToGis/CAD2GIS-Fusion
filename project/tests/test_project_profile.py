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

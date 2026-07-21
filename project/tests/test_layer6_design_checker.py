# -*- coding: utf-8 -*-
"""test_layer6_design_checker.py — 设计合理性检查

样例输入：手构 GISFeature，按 gis_layer_type 分组传入 check_all
期望输出：(DesignHealthReport, List[ValidationItem])
  - 字段检查 rule_required：ZPM 必填非空（规则4.x 口径，决策#6）
  - ZPM REF_SRO/REF_PM 别名兜底：任一非空即视为有值（决策#8）
  - mapping_rate = mapped(standard_code 非空) / total
  - score = max(0, 1 - err*0.05 - warn*0.01)
"""

import pytest

from cad2gis.design_checker import DesignChecker, ValidationItem
from cad2gis.models import GISFeature


def _zpm_required():
    """从真 layer_fields.json 读 ZPM 的 rule_required 字段名列表"""
    checker = DesignChecker()
    fields = checker.layer_fields.get("ZPM", {}).get("fields", [])
    return [f["name"] for f in fields if f.get("rule_required") == "O"]


def _zpm_feat(props=None):
    return GISFeature(handle="h1", feature_type="x", standard_code="4304011",
                      layer="ZPM", fixed_props=props or {})


# ── 字段检查 rule_required + ZPM 别名 ────────────────

class TestFieldCheck:
    def test_zpm_config_has_ref_sro_required(self):
        """前置：确认 ZPM 的 REF_SRO 在 rule_required 中（规则4.11）"""
        required = _zpm_required()
        assert "REF_SRO" in required

    def test_ref_pm_alias_satisfies_ref_sro(self):
        """REF_SRO 留空但 REF_PM 有值 → 别名兜底，不报 4.10（决策#8）"""
        required = _zpm_required()
        props = {f: f"v_{f}" for f in required}  # 全填
        props.pop("REF_SRO", None)               # REF_SRO 留空
        props["REF_PM"] = "PM-001"               # 用别名
        checker = DesignChecker()
        _, items = checker.check_all({"ZPM": [_zpm_feat(props)]})
        field_errors = [it for it in items
                        if it.rule_id == "4.10" and it.layer == "ZPM"]
        assert field_errors == []

    def test_missing_all_required_reports_errors(self):
        """必填全空 → 每个 rule_required 字段报一个 4.10"""
        required = _zpm_required()
        checker = DesignChecker()
        _, items = checker.check_all({"ZPM": [_zpm_feat()]})  # fixed_props 空
        field_errors = [it for it in items
                        if it.rule_id == "4.10" and it.layer == "ZPM"]
        assert len(field_errors) == len(required)

    def test_ref_sro_and_ref_pm_both_empty_reports(self):
        """REF_SRO 空 且 REF_PM 也空 → 无别名兜底 → 报 REF_SRO 的 4.10"""
        required = _zpm_required()
        props = {f: f"v_{f}" for f in required if f != "REF_SRO"}  # 填满除 REF_SRO
        checker = DesignChecker()
        _, items = checker.check_all({"ZPM": [_zpm_feat(props)]})
        ref_sro_errors = [it for it in items
                          if it.rule_id == "4.10" and "REF_SRO" in it.message]
        assert len(ref_sro_errors) == 1

    def test_code_uniqueness_reports_duplicate(self):
        """4b：同图层两要素 CODE 重复 → 4.20"""
        required = _zpm_required()
        props = {f: f"v_{f}" for f in required}
        props["CODE"] = "DUP"
        f1 = GISFeature(handle="h1", feature_type="x", standard_code="4304011",
                        layer="ZPM", fixed_props=dict(props))
        f2 = GISFeature(handle="h2", feature_type="x", standard_code="4304011",
                        layer="ZPM", fixed_props=dict(props))
        checker = DesignChecker()
        _, items = checker.check_all({"ZPM": [f1, f2]})
        dup_errors = [it for it in items if it.rule_id == "4.20"]
        assert len(dup_errors) >= 1


# ── 报告聚合 ─────────────────────────────────────────

class TestReport:
    def test_mapping_rate(self):
        f1 = GISFeature(handle="h1", feature_type="x", standard_code="4304011",
                        layer="ZPM")  # mapped
        f2 = GISFeature(handle="h2", feature_type="x", standard_code="",
                        layer="ZPM")  # unmapped
        checker = DesignChecker()
        report, _ = checker.check_all({"ZPM": [f1, f2]})
        assert report.mapping_rate == 0.5

    def test_score_in_range(self):
        checker = DesignChecker()
        report, _ = checker.check_all({"ZPM": [_zpm_feat()]})
        assert 0.0 <= report.score <= 1.0

    def test_score_decreases_with_errors(self):
        """有错误 → score 低于满分 1.0（score=1-err*0.05-warn*0.01）"""
        checker = DesignChecker()
        report, _ = checker.check_all({"ZPM": [_zpm_feat()]})  # 全空 → 有 errors
        assert report.score < 1.0


class TestValidationItem:
    def test_fields(self):
        it = ValidationItem(rule_id="4.10", category="字段检查", layer="ZPM",
                            severity="ERROR", message="必填字段 REF_SRO 为空",
                            handle="h1")
        assert it.rule_id == "4.10"
        assert it.category == "字段检查"
        assert it.severity == "ERROR"
        assert it.handle == "h1"

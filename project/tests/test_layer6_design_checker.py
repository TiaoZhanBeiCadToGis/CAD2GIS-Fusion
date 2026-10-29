# -*- coding: utf-8 -*-
"""test_layer6_design_checker.py — 设计合理性检查

样例输入：手构 GISFeature，按 gis_layer_type 分组传入 check_all
期望输出：(DesignHealthReport, List[ValidationItem])
  - 字段检查 rule_required：ZPM 必填非空（规则4.x 口径，决策#6）
  - ZPM REF_SRO/REF_PM 别名兜底：任一非空即视为有值（决策#8）
  - mapping_rate = mapped(standard_code 非空) / total
  - score = max(0, 1 - err*0.05 - warn*0.01)
"""

from shapely.geometry import LineString, Point, Polygon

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

    def test_missing_source_fields_are_readiness_not_structural_damage(self):
        """有错误 → score 低于满分 1.0（score=1-err*0.05-warn*0.01）"""
        checker = DesignChecker()
        report, _ = checker.check_all({"ZPM": [_zpm_feat()]})  # 全空 → 有 errors
        assert report.score == 1.0
        assert report.score_breakdown["attribute_completeness"] < 1.0

    def test_field_check_capped_not_zeroed(self):
        """口径 #51:大量字段空不刷穿评分(字段检查封顶扣 0.2)。

        造 50 个 ZPM 全空要素 → 字段检查 ERROR 数百个,但 score 不应为 0
        (字段缺失属数据补全范畴,不扣穿健康评分)。
        """
        checker = DesignChecker()
        feats = [_zpm_feat() for _ in range(50)]  # 50 要素全空必填
        report, items = checker.check_all({"ZPM": feats})
        field_errs = [it for it in items
                      if it.rule_id == "4.10" and it.category == "字段检查"]
        assert len(field_errs) > 50  # 大量字段空 ERROR
        assert report.score > 0.0    # 封顶后不被刷穿
        assert report.score >= 0.7   # 字段检查最多扣 0.2


class TestValidationItem:
    def test_fields(self):
        it = ValidationItem(rule_id="4.10", category="字段检查", layer="ZPM",
                            severity="ERROR", message="必填字段 REF_SRO 为空",
                            handle="h1")
        assert it.rule_id == "4.10"
        assert it.category == "字段检查"
        assert it.severity == "ERROR"
        assert it.handle == "h1"


# ── _device_code 兜底(让孤立性检查对 instance_id 设备生效)──

class TestDeviceCode:
    def test_prefers_fixed_props_code(self):
        """fixed_props.CODE 优先于 instance_id"""
        feat = GISFeature(handle="h1", feature_type="x", standard_code="4103011",
                          layer="BOITE", instance_id="IID",
                          fixed_props={"CODE": "FCODE"})
        assert DesignChecker._device_code(feat) == "FCODE"

    def test_fallback_to_instance_id(self):
        """CODE 空 → 兜底 INSTANCE_ID(#39/#43 提取的 instance_id 可被孤立性检查识别)"""
        feat = GISFeature(handle="h1", feature_type="x", standard_code="4103011",
                          layer="BOITE", instance_id="PBO-001", fixed_props={})
        assert DesignChecker._device_code(feat) == "PBO-001"

    def test_empty_when_neither(self):
        feat = GISFeature(handle="h1", feature_type="x", standard_code="4103011",
                          layer="BOITE", fixed_props={})
        assert DesignChecker._device_code(feat) == ""

    def test_isolation_no_dangling_when_device_has_instance_id(self):
        """BOITE 仅有 instance_id(无 fixed_props.CODE),CABLE.ORIGINE/EXTREMITE 指向它
        → 5.40 不报'端点悬空',逆向2 不报'箱体无光缆连接'

        无 _device_code 兜底时:boite_codes 读 fixed_props.CODE 为空 →
        ORIGINE=PBO-001 找不到 → 误报悬空 + 误报箱体无光缆。
        """
        boite = GISFeature(handle="b1", feature_type="箱体", standard_code="4103011",
                           layer="BOITE", instance_id="PBO-001",
                           fixed_props={"TYPE": "PBO"})
        cable = GISFeature(handle="c1", feature_type="光缆", standard_code="4203011",
                           layer="CABLE", instance_id="CDI-001",
                           geometry=LineString([(0, 0), (10, 0)]),
                           fixed_props={"TYPE_CABLE": "DISTRIBUTION",
                                        "ORIGINE": "PBO-001",
                                        "EXTREMITE": "PBO-001"})
        checker = DesignChecker()
        _, items = checker.check_all({"BOITE": [boite], "CABLE": [cable]})
        isolation_540 = [it for it in items
                         if it.rule_id == "5.40"]
        assert isolation_540 == []  # 既不报悬空也不报箱体无光缆

    def test_fdt_site_is_a_valid_distribution_root_and_endpoint(self):
        """FDT 已统一进入 SITE，也必须能承载 REF_PM 和光缆端点引用。"""
        site = GISFeature(
            handle="s1", feature_type="站点", standard_code="4102011",
            layer="SITE", instance_id="FDT-01", geometry=Point(0, 0),
            fixed_props={"CODE": "FDT-01", "TYPE": "FDT"},
        )
        fat = GISFeature(
            handle="b1", feature_type="箱体", standard_code="4103011",
            layer="BOITE", instance_id="DMPH-1.010.A01", geometry=Point(10, 0),
            fixed_props={
                "CODE": "DMPH-1.010.A01",
                "TYPE": "FAT",
                "REF_PM": "FDT-01",
                "CAPACITE": 16,
            },
        )
        cable = GISFeature(
            handle="c1", feature_type="光缆", standard_code="4203011",
            layer="CABLE", instance_id="CDI-IDN-GOR-DMPH-1.010.A01",
            geometry=LineString([(0, 0), (10, 0)]),
            fixed_props={
                "CODE": "CDI-IDN-GOR-DMPH-1.010.A01",
                "TYPE_CABLE": "DISTRIBUTION",
                "REF_PM": "FDT-01",
                "ORIGINE": "FDT-01",
                "EXTREMITE": "DMPH-1.010.A01",
                "CAPACITE": 1,
            },
        )

        checker = DesignChecker()
        _, items = checker.check_all(
            {"SITE": [site], "BOITE": [fat], "CABLE": [cable]}
        )

        assert [
            item for item in items
            if item.rule_id in {"5.20", "5.30", "5.40", "6.40", "6.60", "7.10", "7.20"}
        ] == []

    def test_fdt_site_is_a_valid_zpm_and_pbo_service_root(self):
        """统一SITE语义下，FDT可作为ZPM和PBO的实际PM/SRO服务根。"""
        site = GISFeature(
            handle="s1", feature_type="站点", standard_code="4102011",
            layer="SITE", instance_id="FDT-01", geometry=Point(1, 1),
            fixed_props={"CODE": "FDT-01", "TYPE": "FDT"},
        )
        zone = GISFeature(
            handle="z1", feature_type="ZPM", standard_code="4304011",
            layer="ZPM", geometry=Polygon([(0, 0), (2, 0), (2, 2), (0, 2)]),
            fixed_props={"CODE": "FDT-01", "REF_SRO": "FDT-01"},
        )
        box = GISFeature(
            handle="b1", feature_type="箱体", standard_code="4103011",
            layer="BOITE", instance_id="PBO-01", geometry=Point(1, 1),
            fixed_props={"CODE": "PBO-01", "TYPE": "PBO", "REF_PM": "FDT-01"},
        )

        checker = DesignChecker()
        _, items = checker.check_all({"SITE": [site], "ZPM": [zone], "BOITE": [box]})

        assert [item for item in items if item.rule_id in {"5.10", "5.20"}] == []


# ── 6.6 端点重合检查容差(与 link_endpoints 共用)──

def _dev_point(handle, x, y, code, btype="PBO"):
    return GISFeature(handle=handle, feature_type="箱体", standard_code="4103011",
                      layer="BOITE", instance_id=code, geometry=Point(x, y),
                      fixed_props={"TYPE": btype})


class TestEndpointTolerance:
    def _cable(self):
        return GISFeature(handle="c1", feature_type="光缆", standard_code="4203011",
                          layer="CABLE", instance_id="CDI-001",
                          geometry=LineString([(0, 0), (10, 0)]),
                          fixed_props={"TYPE_CABLE": "DISTRIBUTION",
                                       "ORIGINE": "PBO-001",
                                       "EXTREMITE": "PBO-002"})

    def test_no_false_positive_within_tolerance(self):
        """设备距线端点 0.5米,endpoint_tolerance=1.0 → 6.60 不报不重合

        link_endpoints 用 1.0 匹配填的 ORIGINE,6.6 用同一 1.0 判重合 → 不误报
        (两者共用 endpoint_link_tolerance 的自洽保证)。
        """
        dev_a = _dev_point("ba", 0.5, 0, "PBO-001")   # 距起点 0.5
        dev_b = _dev_point("bb", 9.5, 0, "PBO-002")   # 距终点 0.5
        checker = DesignChecker()
        _, items = checker.check_all(
            {"BOITE": [dev_a, dev_b], "CABLE": [self._cable()]},
            endpoint_tolerance=1.0,
        )
        not_coincide = [it for it in items
                        if it.rule_id == "6.60" and "不重合" in it.message]
        assert not_coincide == []

    def test_reports_when_tolerance_too_strict(self):
        """同上但 endpoint_tolerance=0.001 → 6.60 报不重合(0.5 >> 0.001)

        赛方成品理想精度 0.001:输入端点不严格重合时如实暴露。
        """
        dev_a = _dev_point("ba", 0.5, 0, "PBO-001")
        dev_b = _dev_point("bb", 9.5, 0, "PBO-002")
        checker = DesignChecker()
        _, items = checker.check_all(
            {"BOITE": [dev_a, dev_b], "CABLE": [self._cable()]},
            endpoint_tolerance=0.001,
        )
        not_coincide = [it for it in items
                        if it.rule_id == "6.60" and "不重合" in it.message]
        assert len(not_coincide) >= 1

    def test_wgs84_interior_incidence_uses_meter_tolerance(self):
        """重投影后，米制拓扑容差必须换算为经纬度单位。

        摩洛哥 BPE 符号锚点与光缆中心线仅有约 7e-8 度的浮点偏差，
        明显小于 1 米；不能继续用硬编码 1e-8 度把它误判为孤立箱体。
        """
        boite = _dev_point("bpe", -9.557871408, 30.436742797,
                           "BPE-AGA-ALB-0002", btype="BPE")
        cable = GISFeature(
            handle="cable",
            feature_type="光缆",
            standard_code="4203011",
            layer="CABLE",
            instance_id="CDI-001",
            geometry=LineString([
                (-9.5581, 30.436742728),
                (-9.5576, 30.436742728),
            ]),
            fixed_props={"TYPE_CABLE": "DISTRIBUTION"},
        )

        checker = DesignChecker()
        _, items = checker.check_all(
            {"BOITE": [boite], "CABLE": [cable]},
            source_epsg=26192,
            expected_epsg=4326,
            endpoint_tolerance=1.0,
        )

        isolated = [
            item for item in items
            if item.rule_id == "5.40" and "孤立无效箱体" in item.message
        ]
        assert isolated == []


# ── dtype 校准(layer_fields.json 字段类型/命名对齐 4 份成品)──

class TestFieldTypeAlignment:
    """校验 layer_fields.json 字段类型/命名已对齐 4 份成品实际 dtype(移植4)"""

    def _fields(self, layer):
        return DesignChecker().layer_fields.get(layer, {}).get("fields", [])

    def test_ptech_type_appui_is_text_not_double(self):
        """硬错修复:PTECH.TYPE_APPUI 实测全为 str(枚举 S=/Moisé/...),原 Double 错"""
        f = next(x for x in self._fields("PTECH") if x["name"] == "TYPE_APPUI")
        assert f["type"] == "Text"

    def test_imb_fields_renamed_to_xlsx_standard(self):
        """2026-07-27: 字段名对齐xlsx标准(COL_MONTANTE/SOUS_SOL_COMMUN/NUM_GESTIONNAIRE)"""
        names = {f["name"] for f in self._fields("IMB")}
        assert "COL_MONTANTE" in names
        assert "NUM_GESTIONNAIRE" in names
        assert "SOUS_SOL_COMMUN" in names
        # 旧名不再存在
        assert "COLONNE_MONTANTE" not in names
        assert "NUM_GESTION" not in names
        assert "SOUS_SOL_COUNT" not in names

    def test_boite_nb_cassettes_max_renamed(self):
        """2026-07-27: 字段名对齐xlsx标准 NB_CASSETTES_MAX"""
        names = {f["name"] for f in self._fields("BOITE")}
        assert "NB_CASSETTES_MAX" in names
        assert "NB_CASSETTES" not in names

    def test_fabriquant_adressse_kept_as_golden_typo(self):
        """成品原样 typo(FABRIQUANT/ADRESSSE)保留,不"纠正"为标准拼写"""
        boite_names = {f["name"] for f in self._fields("BOITE")}
        assert "FABRIQUANT" in boite_names
        assert "FABRICANT" not in boite_names

    def test_aliases_no_typo_rewrite(self):
        """aliases 不再把成品 typo 改写成标准拼写(会致对照失配)"""
        from cad2gis.metrics import _load_truncation_aliases
        al = _load_truncation_aliases()
        assert "FABRIQUANT" not in al  # 不该有 FABRIQUANT→FABRICANT
        assert "ADRESSSE" not in al    # 不该有 ADRESSSE→ADRESSE
        # 新补 4 条遗漏截断名
        assert al.get("TYPE_CLIEN") == "TYPE_CLIENT"
        assert al.get("NB_FIBRE_D") == "NB_FIBRE_DISP"
        assert al.get("COMPOSITIO") == "COMPOSITION"
        assert al.get("COMPL_VOIE") == "COMPLEMENT_VOIE"


def _site(code, site_type="PM", x=0.0, y=0.0):
    return GISFeature(handle=f"s-{code}", feature_type="站点", standard_code="4102011",
                      layer="SITE", instance_id=code, geometry=Point(x, y),
                      fixed_props={"CODE": code, "TYPE": site_type})


def _service_range(code, coords, handle=None):
    return GISFeature(handle=handle or f"z-{code}", feature_type="服务范围",
                      standard_code="4304011", layer="ZPM",
                      geometry=Polygon(coords),
                      fixed_props={"CODE": code,
                                   "ZONE_GENERATION_RULE": "SOURCE_SERVICE_ZONE_DELIVERY_V1"})


class TestSourceServiceRangeApplicability:
    """A source FAT range must not be reported as a missing formal PM zone.

    The delivery intentionally keeps FAT service ranges in ZPM when no
    authoritative PM boundary exists. The checker may warn, but it must not
    turn "no PM boundary observed" into a formal partition error, and it must
    not hide genuine disconnection or formal overlaps.
    """

    def test_service_range_only_zpm_is_a_warning_not_a_formal_partition_error(self):
        site = _site("PM-1")
        zone = _service_range("FAT-AREA-01", [(0, 0), (4, 0), (4, 4), (0, 4)])
        checker = DesignChecker()
        _, items = checker.check_all({"SITE": [site], "ZPM": [zone]})
        presence = [it for it in items if it.rule_id == "5.10"]
        assert presence, "缺少 PM 分区的现状必须保留为可审阅项"
        assert all(it.severity == "WARNING" for it in presence)
        assert any(it.detail and it.detail.get("source_service_range_is_not_pm_boundary")
                   for it in presence)
        assert not any(it.severity == "ERROR" and it.rule_id == "5.10" for it in items)

    def test_formal_zone_still_reports_missing_pm_as_error(self):
        site = _site("PM-1")
        zone = GISFeature(handle="z-formal", feature_type="ZPM", standard_code="4304011",
                          layer="ZPM", geometry=Polygon([(0, 0), (4, 0), (4, 4), (0, 4)]),
                          fixed_props={"CODE": "PM-9", "REF_SRO": "PM-9"})
        checker = DesignChecker()
        _, items = checker.check_all({"SITE": [site], "ZPM": [zone]})
        errors = [it for it in items if it.rule_id == "5.10" and it.severity == "ERROR"]
        assert errors, "正式 ZPM 与 PM 编号不一致时仍必须报错"

    def test_uncoded_cable_with_pm_endpoint_is_not_reported_as_no_outgoing_cable(self):
        site = _site("PM-1")
        box = GISFeature(handle="b1", feature_type="箱体", standard_code="4103011",
                         layer="BOITE", instance_id="BPE-1", geometry=Point(9, 0),
                         fixed_props={"CODE": "BPE-1", "TYPE": "BPE"})
        cable = GISFeature(handle="c1", feature_type="光缆", standard_code="4203011",
                           layer="CABLE", geometry=LineString([(0, 0), (9, 0)]),
                           fixed_props={"ORIGINE": "PM-1", "EXTREMITE": "BPE-1"})
        checker = DesignChecker()
        _, items = checker.check_all(
            {"SITE": [site], "BOITE": [box], "CABLE": [cable]},
            endpoint_tolerance=1.0,
        )
        no_outgoing = [it for it in items if it.rule_id == "5.30"]
        assert no_outgoing and all(it.severity == "WARNING" for it in no_outgoing)
        assert all(it.detail and it.detail.get("connected_role_unstated") for it in no_outgoing)

    def test_pm_without_any_cable_still_reports_missing_distribution(self):
        site = _site("PM-1")
        checker = DesignChecker()
        _, items = checker.check_all({"SITE": [site]})
        no_outgoing = [it for it in items if it.rule_id == "5.30"]
        assert no_outgoing and all(it.severity == "ERROR" for it in no_outgoing)

    def test_overlapping_source_ranges_warn_but_formal_overlap_stays_error(self):
        first = _service_range("FAT-AREA-01", [(0, 0), (4, 0), (4, 4), (0, 4)], handle="z1")
        second = _service_range("FAT-AREA-02", [(2, 0), (6, 0), (6, 4), (2, 4)], handle="z2")
        checker = DesignChecker()
        _, items = checker.check_all({"ZPM": [first, second]})
        overlaps = [it for it in items if it.rule_id == "6.10"]
        assert overlaps and all(it.severity == "WARNING" for it in overlaps)
        assert all(it.detail.get("source_service_range") for it in overlaps)

        formal_one = GISFeature(handle="f1", feature_type="ZPM", standard_code="4304011",
                                layer="ZPM", geometry=Polygon([(0, 0), (4, 0), (4, 4), (0, 4)]),
                                fixed_props={"CODE": "A", "REF_SRO": "A"})
        formal_two = GISFeature(handle="f2", feature_type="ZPM", standard_code="4304011",
                                layer="ZPM", geometry=Polygon([(2, 0), (6, 0), (6, 4), (2, 4)]),
                                fixed_props={"CODE": "B", "REF_SRO": "B"})
        checker = DesignChecker()
        _, items = checker.check_all({"ZPM": [formal_one, formal_two]})
        overlaps = [it for it in items if it.rule_id == "6.10"]
        assert overlaps and all(it.severity == "ERROR" for it in overlaps)


class TestSubtypeValueDomain:
    """扩展后 Type boite.csv 含新子类型(FDT/CLOSURE/SLIMBOX 等)"""

    def test_new_subtypes_in_domain(self):
        checker = DesignChecker()
        domain = checker.value_domains.get("TYPE", set())
        for sub in ["FDT", "FAT", "CLOSURE", "SPLITTER", "OTB", "ONT",
                    "SLIMBOX", "BLACKBOX", "ACCESS_BOX"]:
            assert sub in domain, f"缺子类型 {sub}"

    def test_legacy_subtypes_retained(self):
        """原 4 个子类型(BPE/PBO/BPI/PTO)保留不丢"""
        checker = DesignChecker()
        domain = checker.value_domains.get("TYPE", set())
        for sub in ["BPE", "PBO", "BPI", "PTO"]:
            assert sub in domain

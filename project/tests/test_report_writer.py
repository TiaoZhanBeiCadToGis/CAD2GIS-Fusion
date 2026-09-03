# -*- coding: utf-8 -*-
"""test_report_writer.py — 审计报告生成(HTML + JSON)

移植自队友 ArtefactWriter,扩展主干独有 DesignHealthReport section。
造一个最小 PipelineContext,断言:
  - _report.json / _report.html 生成
  - JSON 含 entity_inventory / counters / review_queue / findings / health
  - HTML 含 6 个 section 标题
"""

import json
from pathlib import Path


from cad2gis.context import PipelineContext
from cad2gis.models import (
    CADPrimitive, DesignHealthReport, ErrorAnalysis, Evidence, GISFeature,
    SemanticResult,
)
from cad2gis.report_writer import ReportWriter
from shapely.geometry import LineString, Point


def _make_ctx(tmp_path) -> PipelineContext:
    """造一个含全部报告所需数据的最小 ctx。"""
    ctx = PipelineContext()
    ctx.input_path = str(tmp_path / "demo.dxf")
    ctx.output_path = str(tmp_path)
    ctx.source_epsg = 4326
    ctx.target_epsg = 4326

    # primitives(供 entity_inventory 间接 + 计数)
    ctx.primitives = [
        CADPrimitive(handle="h1", entity_type="POINT", layer="IMB",
                     geometry=Point(1, 2), source_file="demo.dxf"),
        CADPrimitive(handle="h2", entity_type="LWPOLYLINE", layer="CABLE",
                     geometry=LineString([(0, 0), (1, 1)]), source_file="demo.dxf"),
    ]
    ctx.annotations = [
        CADPrimitive(handle="t1", entity_type="TEXT", layer="NOTES",
                     geometry=Point(2, 3), text_content="ODF01 144FO",
                     source_file="demo.dxf"),
    ]
    ctx.cleaned_primitives = list(ctx.primitives)

    # semantic_results(供 review_queue 筛选)
    ctx.semantic_results = [
        SemanticResult(handle="h1", feature_type="楼宇", standard_code="4101011",
                       ext_code=1, confidence=0.9, source="rule"),
        SemanticResult(handle="h2", feature_type="光缆", standard_code="4202011",
                       ext_code=1, confidence=0.3, review_required=True, source="geometry",
                       evidence=[Evidence("geometry_pattern", "LineString", "geometry_pattern", ("h2",))]),
    ]

    # gis_features
    ctx.gis_features = [
        GISFeature(handle="h1", feature_type="楼宇", standard_code="4101011",
                   layer="IMB", confidence=0.9),
        GISFeature(handle="h2", feature_type="光缆", standard_code="4202011",
                   layer="CABLE", confidence=0.3),
    ]

    # entity_inventory(移植1 产物)
    ctx.stats["entity_inventory"] = {
        "all": {"POINT": 1, "LWPOLYLINE": 1, "RAY": 1},
        "unsupported": {"RAY": 1},
    }
    # 版面过滤计数(移植 stage2 剩余)
    ctx.stats["ignored_layout_features"] = 3
    # validation_items(层6 产物)
    ctx.stats["validation_items"] = [
        {"rule_id": "4.10", "category": "字段检查", "layer": "IMB",
         "severity": "WARNING", "message": "CAPACITE 缺失", "handle": "h1"},
        {"rule_id": "5.4", "category": "孤立性检查", "layer": "CABLE",
         "severity": "ERROR", "message": "端点未接 BOITE", "handle": "h2"},
    ]

    # health_report
    ea = ErrorAnalysis()
    ea.integrity["missing_attribute"] = 1
    ea.accuracy["semantic_error"] = 1
    ctx.health_report = DesignHealthReport(
        total_entities=2, mapped_entities=2, score=0.94,
        error_analysis=ea,
        topology_issues=[{"edge": "h2", "issue": "dangling"}],
        unmapped_entities=[],
        warnings=["图层名失配"], suggestions=["补 BOM→BOITE 映射"],
    )
    return ctx


class TestReportWriter:
    def test_fusion_audit_section_is_absent_when_mode_did_not_run(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        ctx.stats["review_queue"] = []

        json_path, _ = ReportWriter().write(ctx=ctx, output_path=str(tmp_path))
        report = json.loads(json_path.read_text(encoding="utf-8"))

        assert "fusion_audit" not in report

    def test_json_exposes_final_field_fill_and_dwg_participant_audit(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        ctx.stats["review_queue"] = []
        ctx.stats["field_fill_report"] = {
            "project_participants": {
                "source": "DWG_TITLE_BLOCK",
                "participants": [{"canonical_name": "FiberHome"}],
            },
            "strict_evidence_migration": {"attached": 3},
            "field_evidence_validation": {"invalid": 0},
        }

        json_path, _ = ReportWriter().write(ctx=ctx, output_path=str(tmp_path))
        report = json.loads(json_path.read_text(encoding="utf-8"))

        assert report["field_fill_report"] == ctx.stats["field_fill_report"]
        assert report["field_fill_report"]["project_participants"]["source"] == "DWG_TITLE_BLOCK"

    def test_fusion_audit_section_is_present_after_explicit_run(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        ctx.stats["review_queue"] = []
        ctx.stats["fusion_audit"] = {"relations": {"issues": []}}

        json_path, html_path = ReportWriter().write(
            ctx=ctx, output_path=str(tmp_path),
        )
        report = json.loads(json_path.read_text(encoding="utf-8"))

        assert report["fusion_audit"] == {"relations": {"issues": []}}
        assert "Fusion 融合审计" in html_path.read_text(encoding="utf-8")

    def test_writes_json_and_html(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        # review_queue 由 pipeline.stage7 填,这里手动填(测试 ReportWriter 本身)
        from cad2gis.active_learning import select_active_samples
        ctx.stats["review_queue"] = select_active_samples(
            ctx.semantic_results, threshold=0.6,
            primitives_by_handle={p.handle: p for p in ctx.cleaned_primitives},
        )
        json_path, html_path = ReportWriter().write(ctx=ctx, output_path=str(tmp_path))
        assert json_path.exists() and html_path.exists()
        assert json_path.name == "demo_report.json"
        assert html_path.name == "demo_report.html"

    def test_json_contains_all_sections(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        from cad2gis.active_learning import select_active_samples
        ctx.stats["review_queue"] = select_active_samples(
            ctx.semantic_results, threshold=0.6,
            primitives_by_handle={p.handle: p for p in ctx.cleaned_primitives},
        )
        json_path, _ = ReportWriter().write(ctx=ctx, output_path=str(tmp_path))
        report = json.loads(json_path.read_text(encoding="utf-8"))
        assert "entity_inventory" in report
        assert report["text_inventory"]["cad_entities"]["TEXT"] == 1
        assert report["text_inventory"]["nonempty_annotations"] == 1
        assert report["text_inventory"]["geometry_representation"] == "INTERNAL_CAD_PRIMITIVE_ANCHORS"
        assert "coordinate_transform" in report
        assert "telecom_delivery" in report
        assert report["entity_inventory"]["all"]["POINT"] == 1
        assert report["entity_inventory"]["unsupported"]["RAY"] == 1
        assert "counters" in report
        assert report["counters"]["cad_entities_total"] == 3
        assert report["counters"]["unsupported_entities"] == 1
        assert report["counters"]["mapped_features"] == 2
        assert report["counters"]["validation_errors"] == 1
        assert report["counters"]["validation_warnings"] == 1
        assert report["counters"]["review_required"] == 1  # h2 conf=0.3
        assert "findings" in report and len(report["findings"]) == 2
        assert "review_queue" in report and len(report["review_queue"]) == 1
        assert "health" in report
        assert report["health"]["available"] is True
        assert report["health"]["score"] == 0.94
        assert report["health"]["error_analysis"]["total_errors"] == 2
        # feature_type_counts(中文,与 gpkg FEATURE_TYPE 同源):楼宇+光缆各 1
        assert "feature_type_counts" in report
        assert report["feature_type_counts"].get("楼宇") == 1
        assert report["feature_type_counts"].get("光缆") == 1
        assert sum(report["feature_type_counts"].values()) == 2

    def test_html_contains_all_sections(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        from cad2gis.active_learning import select_active_samples
        ctx.stats["review_queue"] = select_active_samples(
            ctx.semantic_results, threshold=0.6,
            primitives_by_handle={p.handle: p for p in ctx.cleaned_primitives},
        )
        _, html_path = ReportWriter().write(ctx=ctx, output_path=str(tmp_path))
        html_text = html_path.read_text(encoding="utf-8")
        for section in ["1. 统计", "2. CAD 图元清单", "3. 校验结果",
                        "4. 待人工复核", "5. 误差分析", "6. 其他问题"]:
            assert section in html_text, f"缺 section: {section}"
        # 2d. feature_type 中文分布节(与 gpkg FEATURE_TYPE 同源)
        assert "2d. 按 feature_type 分类" in html_text
        assert "楼宇" in html_text and "光缆" in html_text
        # 未支持标红 + 含 RAY
        assert "RAY" in html_text
        # 误差分析三维度
        assert "完整性" in html_text and "准确性" in html_text and "一致性" in html_text
        # UTF-8 中文未乱码
        assert "字段检查" in html_text

    def test_report_dir_resolves_from_ctx_output_path(self, tmp_path):
        """ctx.output_path 是目录时,报告写该目录"""
        ctx = _make_ctx(tmp_path)
        from cad2gis.active_learning import select_active_samples
        ctx.stats["review_queue"] = select_active_samples(
            ctx.semantic_results, threshold=0.6,
            primitives_by_handle={p.handle: p for p in ctx.cleaned_primitives},
        )
        json_path, html_path = ReportWriter().write(ctx=ctx)
        assert Path(json_path).parent == tmp_path

    def test_health_unavailable_does_not_crash(self, tmp_path):
        """health_report=None 时报告仍生成(health.available=False)"""
        ctx = _make_ctx(tmp_path)
        ctx.health_report = None
        ctx.stats["review_queue"] = []
        json_path, html_path = ReportWriter().write(ctx=ctx, output_path=str(tmp_path))
        report = json.loads(json_path.read_text(encoding="utf-8"))
        assert report["health"]["available"] is False
        assert html_path.exists()


class TestIgnoredCount:
    def test_ignored_layout_in_counters(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        from cad2gis.active_learning import select_active_samples
        ctx.stats["review_queue"] = select_active_samples(
            ctx.semantic_results, threshold=0.6,
            primitives_by_handle={p.handle: p for p in ctx.cleaned_primitives},
        )
        json_path, _ = ReportWriter().write(ctx=ctx, output_path=str(tmp_path))
        report = json.loads(json_path.read_text(encoding="utf-8"))
        assert report["counters"]["ignored_layout_features"] == 3


class TestEvidenceInReport:
    def test_review_queue_has_evidence(self, tmp_path):
        """review_queue 项含 evidence 字段(h2 有 geometry_pattern evidence)"""
        ctx = _make_ctx(tmp_path)
        from cad2gis.active_learning import select_active_samples
        ctx.stats["review_queue"] = select_active_samples(
            ctx.semantic_results, threshold=0.6,
            primitives_by_handle={p.handle: p for p in ctx.cleaned_primitives},
        )
        json_path, html_path = ReportWriter().write(ctx=ctx, output_path=str(tmp_path))
        report = json.loads(json_path.read_text(encoding="utf-8"))
        rq = report["review_queue"]
        assert len(rq) == 1  # h2 conf=0.3
        assert rq[0]["evidence"]  # 非空
        assert "geometry_pattern" in rq[0]["evidence"]
        # HTML review_queue 表头含 evidence 列
        html_text = html_path.read_text(encoding="utf-8")
        assert "<th>evidence</th>" in html_text


class TestAutoConversionRate:
    """自动转换率口径 #51:counters 含 auto_accepted / auto_conversion_rate。"""

    def test_counters_have_auto_accepted(self, tmp_path):
        ctx = _make_ctx(tmp_path)
        from cad2gis.active_learning import select_active_samples
        ctx.stats["review_queue"] = select_active_samples(
            ctx.semantic_results, threshold=0.6,
            primitives_by_handle={p.handle: p for p in ctx.cleaned_primitives},
        )
        json_path, html_path = ReportWriter().write(ctx=ctx, output_path=str(tmp_path))
        report = json.loads(json_path.read_text(encoding="utf-8"))
        # 2 mapped_features - 1 review(h2)= 1 auto
        assert report["counters"]["auto_accepted"] == 1
        assert report["counters"]["auto_conversion_rate"] == 0.5
        # HTML 也渲染(metric_rows 通用遍历)
        html_text = html_path.read_text(encoding="utf-8")
        assert "auto_accepted" in html_text
        assert "auto_conversion_rate" in html_text


class TestCrsInReport:
    """crs 块的 detected 字段 + status 三态(declared/passthrough/unresolved)"""

    def test_declared_when_epsg_set(self, tmp_path):
        """显式声明 source_epsg → status=declared"""
        ctx = _make_ctx(tmp_path)
        ctx.source_epsg = 4326
        ctx.target_epsg = None
        ctx.stats["review_queue"] = []
        json_path, _ = ReportWriter().write(ctx=ctx, output_path=str(tmp_path))
        report = json.loads(json_path.read_text(encoding="utf-8"))
        assert report["crs"]["status"] == "declared"
        assert report["crs"]["source_epsg"] == 4326
        # 无检测时 detected 是空 dict,不崩
        assert report["crs"]["detected"] == {}

    def test_passthrough_when_projected_meters_detected(self, tmp_path):
        """未声明 epsg 但检测到投影米 → status=passthrough"""
        ctx = _make_ctx(tmp_path)
        ctx.source_epsg = None
        ctx.target_epsg = None
        ctx.stats["review_queue"] = []
        ctx.stats["crs_detection"] = {
            "coord_type": "projected_meters",
            "candidate_epsg": [32629],
            "note": "检测到投影米坐标(疑似 UTM)",
        }
        json_path, html_path = ReportWriter().write(ctx=ctx, output_path=str(tmp_path))
        report = json.loads(json_path.read_text(encoding="utf-8"))
        assert report["crs"]["status"] == "passthrough"
        assert report["crs"]["detected"]["coord_type"] == "projected_meters"
        # HTML 渲染检测说明
        html_text = html_path.read_text(encoding="utf-8")
        assert "projected_meters" in html_text
        assert "EPSG:32629" in html_text

    def test_unresolved_when_no_epsg_no_detection(self, tmp_path):
        """未声明且无检测(或 unknown)→ status=unresolved"""
        ctx = _make_ctx(tmp_path)
        ctx.source_epsg = None
        ctx.target_epsg = None
        ctx.stats["review_queue"] = []
        # 不设 crs_detection → detected={}
        json_path, _ = ReportWriter().write(ctx=ctx, output_path=str(tmp_path))
        report = json.loads(json_path.read_text(encoding="utf-8"))
        assert report["crs"]["status"] == "unresolved"

    def test_web_mercator_also_passthrough(self, tmp_path):
        """检测到 Web Mercator(3857 量级)→ status=passthrough"""
        ctx = _make_ctx(tmp_path)
        ctx.source_epsg = None
        ctx.target_epsg = None
        ctx.stats["review_queue"] = []
        ctx.stats["crs_detection"] = {
            "coord_type": "web_mercator_likely",
            "candidate_epsg": [],
            "note": "疑似 EPSG:3857",
        }
        json_path, html_path = ReportWriter().write(ctx=ctx, output_path=str(tmp_path))
        report = json.loads(json_path.read_text(encoding="utf-8"))
        assert report["crs"]["status"] == "passthrough"
        html_text = html_path.read_text(encoding="utf-8")
        assert "web_mercator_likely" in html_text

    def test_unknown_detection_still_unresolved(self, tmp_path):
        """检测到 unknown(无法判定)→ status 仍 unresolved,HTML 不显示检测行"""
        ctx = _make_ctx(tmp_path)
        ctx.source_epsg = None
        ctx.target_epsg = None
        ctx.stats["review_queue"] = []
        ctx.stats["crs_detection"] = {
            "coord_type": "unknown",
            "candidate_epsg": [],
            "note": "无法判定",
        }
        json_path, html_path = ReportWriter().write(ctx=ctx, output_path=str(tmp_path))
        report = json.loads(json_path.read_text(encoding="utf-8"))
        assert report["crs"]["status"] == "unresolved"
        # unknown 不渲染检测 HTML 片段(无 crs_det_html)
        html_text = html_path.read_text(encoding="utf-8")
        assert "无法判定" not in html_text

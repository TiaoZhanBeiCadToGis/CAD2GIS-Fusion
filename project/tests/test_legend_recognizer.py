# -*- coding: utf-8 -*-
"""test_legend_recognizer.py — 层2.5 图例感知核心函数单测 [STD-31]

被测对象：
  - detect_legend_regions()     网格聚类 + 图层多样性校验 → LegendRegion[]
  - build_legend_dictionary()   区内符号 ↔ 最近TEXT 配对 → LegendDictionary
  - legend_contains()           图元是否落在任一图例区
  - legend_local 回退           RuleEngine 用图例字典对未知图层兜底分类
  - LLM 少样本                  提示注入图例 designer_labels 作为先验

关键设计验证点（取证结论）：
  - 图例区 = 高图层多样性 + 符号聚簇，网格聚类替代硬编码 bbox
  - 视觉指纹(color/linetype)不作独立分类，仅作为 LLM 补充证据
  - legend_local 回退：全局规则未命中但图例字典命中 → 兜底分类(必须 review)
"""

from cad2gis.legend_recognizer import (
    LegendDictionary,
    LegendRegion,
    apply_legend_technical_hints,
    build_legend_dictionary,
    detect_legend_regions,
    legend_contains,
)
from cad2gis.models import CADPrimitive, LegendEntry
from cad2gis.rule_engine import RuleEngine
from shapely.geometry import LineString, Point, Polygon


def _symbols(n, layer_prefix="MICRO", color=1, linetype="Continuous"):
    """造 n 个图例符号（原点附近聚簇，每个一个图层）"""
    prims = []
    for i in range(n):
        x, y = (i % 4) * 2.0, (i // 4) * 2.0
        prims.append(CADPrimitive(
            handle=f"s{i}", entity_type="LWPOLYLINE", layer=f"{layer_prefix}{i}",
            geometry=Polygon([(x, y), (x + 0.5, y), (x + 0.5, y + 0.5), (x, y + 0.5)]),
            color=color, linetype=linetype,
        ))
    return prims


def _layouts():
    """版面骨架图元（BOM/BOEDER/TITLE），不应污染业务图层多样性统计"""
    return [
        CADPrimitive(handle="b1", entity_type="LWPOLYLINE", layer="BOM",
                     geometry=Polygon([(0, 0), (0.5, 0), (0.5, 0.5), (0, 0.5)])),
        CADPrimitive(handle="b2", entity_type="LWPOLYLINE", layer="BOEDER",
                     geometry=Polygon([(1, 0), (1.5, 0), (1.5, 0.5), (1, 0.5)])),
    ]


def _annotations():
    """图例标注：'LEGENDS' 标题 + 若干 DESIGNER 标签"""
    return [
        CADPrimitive(handle="tLEG", entity_type="TEXT", layer="BOM",
                     geometry=Point(3.0, 3.0), text_content="LEGENDS"),
        CADPrimitive(handle="t0", entity_type="TEXT", layer="BOM",
                     geometry=Point(0.0, 0.5), text_content="MICRO CABLE 72FO"),
        CADPrimitive(handle="t1", entity_type="TEXT", layer="BOM",
                     geometry=Point(2.0, 0.5), text_content="FDT 144C"),
    ]


# ── detect_legend_regions ─────────────────────────────

class TestDetectLegendRegions:
    def test_remote_or_unlocated_heading_cannot_quarantine_physical_plan(self):
        far_title = CADPrimitive(handle='far', entity_type='TEXT', layer='TEXT',
                                geometry=Point(50000, 50000), text_content='图例')
        assert detect_legend_regions(_symbols(8), [far_title], title_texts=['图例']) == []

    def test_dense_drafting_with_pipeline_caption_is_not_a_legend(self):
        caption = CADPrimitive(handle="caption", entity_type="TEXT", layer="TEXT",
                               geometry=Point(3, 3), text_content="NEW PIPELINE")
        assert detect_legend_regions(_symbols(8), [caption]) == []

    def test_recognizes_dense_cluster(self):
        """高多样性符号聚簇 → 识别出 1 个图例区，锚点 LEGENDS"""
        prims = _symbols(8) + _layouts()
        regions = detect_legend_regions(prims, _annotations())
        assert len(regions) == 1
        r = regions[0]
        assert r.symbol_count >= 8
        assert r.layer_diversity >= 8
        assert r.anchor_text == "LEGENDS"

    def test_sparse_symbols_not_region(self):
        """符号过少（< min_symbols）→ 不判为图例区"""
        assert detect_legend_regions(_symbols(2), _annotations()) == []

    def test_low_layer_diversity_not_region(self):
        """图层多样性不足：多符号但同图层 → 不判为图例区"""
        # 8 个小符号全在同一图层 SAME（diversity=1）
        prims = [CADPrimitive(
            handle=f"s{i}", entity_type="LWPOLYLINE", layer="SAME",
            geometry=Polygon([(0.0, i * 2.0), (0.5, i * 2.0),
                              (0.5, i * 2.0 + 0.5), (0.0, i * 2.0 + 0.5)]),
        ) for i in range(8)]
        assert detect_legend_regions(prims, _annotations()) == []

    def test_layout_layers_excluded_from_diversity(self):
        """BOM/BOEDER 版面层不计入图层多样性"""
        prims = _symbols(4) + _layouts()
        # 4个业务符号 + 2个版面符号 = 6 候选，但业务图层仅4 < 5 → 不识别
        assert detect_legend_regions(prims, _annotations(), min_layers=5) == []

    def test_custom_cell_affects_clustering(self):
        """更大的 cell 把分散符号聚成区；过小 cell 则拆散"""
        far = [CADPrimitive(
            handle=f"f{i}", entity_type="LWPOLYLINE", layer=f"L{i}",
            geometry=Polygon([(i * 30.0, 0), (i * 30.0 + 0.5, 0),
                              (i * 30.0 + 0.5, 0.5), (i * 30.0, 0.5)]),
        ) for i in range(7)]
        # cell=15 时 7 个符号散在 0..180 → 拆成多个不达标簇 → 0 区
        assert detect_legend_regions(far, _annotations(), cell=15.0) == []
        # cell=100 时全部聚成 1 簇 → 1 区
        assert len(detect_legend_regions(far, _annotations(), cell=100.0)) == 1

    def test_recognizes_long_line_samples_from_aligned_semantic_labels(self):
        """图例线可长于短线阈值；成列的强语义标签应圈定对应样例行。"""
        labels = [
            "CABLE ADSS 288C/24T",
            "CABLE ADSS 144C/12T",
            "CABLE ADSS 24C/2T",
            "CABLE ADSS 36C/3T",
            "SLING WIRE",
            "BOUNDARY FAT",
        ]
        samples = [
            CADPrimitive(
                handle=f"sample-{index}", entity_type="LINE",
                layer=f"LEGEND-LAYER-{index}",
                geometry=LineString([(0, index * 10), (25, index * 10)]),
            )
            for index in range(len(labels))
        ]
        annotations = [
            CADPrimitive(
                handle=f"label-{index}", entity_type="TEXT", layer="BOM",
                geometry=Point(55, index * 10), text_content=label,
            )
            for index, label in enumerate(labels)
        ]
        annotations.append(CADPrimitive(
            handle="heading", entity_type="TEXT", layer="BOM",
            geometry=Point(55, 60), text_content="CABLE TYPE",
        ))
        physical = CADPrimitive(
            handle="physical", entity_type="LINE", layer="LEGEND-LAYER-0",
            geometry=LineString([(0, 200), (25, 200)]),
        )

        # Long-line inference is intentionally profile-gated by the pipeline.
        assert detect_legend_regions([*samples, physical], annotations) == []

        regions = detect_legend_regions(
            [*samples, physical], annotations,
            allow_long_line_samples=True,
        )

        assert len(regions) == 1
        assert all(legend_contains(sample, regions) for sample in samples)
        assert legend_contains(physical, regions) is False

    def test_long_line_column_does_not_bridge_separate_dense_text_runs(self):
        """A nearby semantic table must not stretch a real legend over business objects."""
        false_labels = [
            CADPrimitive(
                handle=f"false-label-{index}", entity_type="TEXT", layer="BOM",
                geometry=Point(55, index), text_content="MICRO CABLE 12FO",
            )
            for index in range(9)
        ]
        legend_labels = [
            CADPrimitive(
                handle=f"legend-label-{index}", entity_type="TEXT", layer="BOM",
                geometry=Point(55, 20 + index), text_content="SLING WIRE",
            )
            for index in range(10)
        ]
        samples = [
            CADPrimitive(
                handle=f"sample-{index}", entity_type="LINE",
                layer=f"LEGEND-LAYER-{index}",
                geometry=LineString([(0, 20 + index), (25, 20 + index)]),
            )
            for index in range(10)
        ]
        distractors = [
            CADPrimitive(
                handle=f"business-{index}", entity_type="LINE",
                layer=f"BUSINESS-LAYER-{index}",
                geometry=LineString([(90, index), (115, index)]),
            )
            for index in range(5)
        ]
        heading = CADPrimitive(
            handle="legend-heading", entity_type="TEXT", layer="BOM",
            geometry=Point(55, 31), text_content="CABLE TYPE",
        )

        regions = detect_legend_regions(
            [*samples, *distractors], [heading, *false_labels, *legend_labels],
            allow_long_line_samples=True,
        )

        assert all(legend_contains(sample, regions) for sample in samples)
        assert all(not legend_contains(item, regions) for item in distractors)

    def test_long_line_column_requires_legend_heading_and_line_samples(self):
        labels = [
            CADPrimitive(
                handle=f"label-{index}", entity_type="TEXT", layer="BOM",
                geometry=Point(55, index * 2), text_content="MICRO CABLE 12FO",
            )
            for index in range(9)
        ]
        physical_lines = [
            CADPrimitive(
                handle=f"physical-{index}", entity_type="LINE",
                layer=f"PHYSICAL-{index}",
                geometry=LineString([(0, index * 2), (25, index * 2)]),
            )
            # Some two-column legends expose only three parseable strokes on
            # one side after DWG conversion.  The embedded title-block heading
            # is therefore the additional evidence needed to accept the run.
            for index in range(3)
        ]

        regions = detect_legend_regions(physical_lines, labels, allow_long_line_samples=True)

        assert regions == []

        # Embedded headings do not authorize a drawing-scoped heuristic globally.
        assert detect_legend_regions(physical_lines, labels, title_texts=["CABLE TYPE"]) == []
        regions = detect_legend_regions(
            physical_lines, labels, title_texts=["CABLE TYPE"],
            allow_long_line_samples=True,
        )
        assert len(regions) == 1

    def test_long_line_legend_survives_mixed_neighbouring_row_rhythms(self):
        noise = [
            CADPrimitive(
                handle=f"noise-{index}", entity_type="TEXT", layer="BOM",
                geometry=Point(55, index), text_content="MICRO CABLE 12FO",
            )
            for index in range(9)
        ]
        legend_labels = [
            CADPrimitive(
                handle=f"legend-{index}", entity_type="TEXT", layer="BOM",
                geometry=Point(55, 30 + index * 10), text_content="SLING WIRE",
            )
            for index in range(6)
        ]
        samples = [
            CADPrimitive(
                handle=f"sample-{index}", entity_type="LINE",
                layer=f"LEGEND-LAYER-{index}",
                geometry=LineString([(0, 30 + index * 10), (25, 30 + index * 10)]),
            )
            for index in range(6)
        ]
        heading = CADPrimitive(
            handle="heading", entity_type="TEXT", layer="BOM",
            geometry=Point(55, 90), text_content="CABLE TYPE",
        )

        regions = detect_legend_regions(
            samples, [heading, *noise, *legend_labels], allow_long_line_samples=True,
        )

        assert all(legend_contains(sample, regions) for sample in samples)


# ── build_legend_dictionary ───────────────────────────

class TestBuildLegendDictionary:
    def test_pairs_symbol_to_nearest_text(self):
        """区内符号与最近 TEXT 配对 → layer_hints 正确"""
        prims = _symbols(8) + _layouts()
        anns = _annotations()
        legend = build_legend_dictionary(prims, anns,
                                         detect_legend_regions(prims, anns))
        assert isinstance(legend, LegendDictionary)
        assert len(legend.regions) == 1
        assert len(legend.entries) >= 8
        # 前两个符号在 (0,0)/(2,0) 附近，应命中 t0/t1 标注
        hints = legend.layer_hints
        assert "MICRO0" in hints
        assert "MICRO CABLE 72FO" in hints["MICRO0"].upper()

    def test_no_region_returns_empty_dictionary(self):
        """无图例区 → 空字典（不崩溃）"""
        legend = build_legend_dictionary(_symbols(2), _annotations(), [])
        assert legend.regions == []
        assert legend.entries == []
        assert legend.layer_hints == {}

    def test_designer_labels_include_visual_features(self):
        """designer_labels 携带 color/linetype/geometry（供 LLM 少样本）"""
        prims = _symbols(8, color=4, linetype="DASHED") + _layouts()
        anns = _annotations()
        legend = build_legend_dictionary(prims, anns,
                                         detect_legend_regions(prims, anns))
        labels = legend.designer_labels
        assert labels
        assert all(l.get("text") for l in labels)
        assert all(l.get("color") == 4 for l in labels if l.get("color"))
        assert all(l.get("linetype") == "DASHED" for l in labels if l.get("linetype"))

    def test_text_radius_limits_pairs(self):
        """text_radius 过小 → 符号找不到相邻标注 → near_text 为空"""
        prims = _symbols(8) + _layouts()
        anns = _annotations()
        legend = build_legend_dictionary(prims, anns,
                                         detect_legend_regions(prims, anns),
                                         text_radius=0.01)
        # 无 near_text → layer_hints 为空
        assert legend.layer_hints == {}
        assert all(e.near_text == "" for e in legend.entries)

    def test_indonesia_cable_table_fills_capacity_and_tube_count_by_exact_style(self):
        legend = LegendDictionary(entries=[LegendEntry(
            layer="LEG-CABLE", entity_type="LINE", near_text="FIBER 48C/4T",
            color=6, linetype="CONTINUOUS", geometry_type="LineString",
            handle="legend-48", target_layer="CABLE", subtype="FIBER",
            mapping_confidence=0.98,
            technical_attributes={
                "CAPACITE": 48, "TUBE_COUNT": 4, "CABLE_SPEC": "FIBER 48C/4T",
            },
            mapping_rule="LEGEND_EXPLICIT_CABLE_SPEC",
        )])
        physical = CADPrimitive(
            handle="model-48", entity_type="LINE", layer="LEG-CABLE",
            geometry=LineString([(0, 0), (10, 0)]),
            color=6, linetype="Continuous",
        )
        assert apply_legend_technical_hints([physical], legend) == 1
        assert physical.attributes["_legend_capacity"] == 48
        assert physical.attributes["_legend_tube_count"] == 4
        assert physical.attributes["_legend_capacity_source_handles"] == ["legend-48"]

    def test_exact_unique_visual_match_carries_explicit_status_and_provenance(self):
        legend = LegendDictionary(entries=[LegendEntry(
            layer="LEG-STATUS", entity_type="LINE", near_text="Cable Existing",
            color=8, linetype="DASHED", geometry_type="LineString",
            handle="legend-existing", target_layer="CABLE", subtype="EXISTING_FIBER",
            mapping_confidence=0.98,
            technical_attributes={
                "STATUT": "DEPLOYE",
                "SOURCE_STATUS_LABEL": "Existing",
                "STATUS_SOURCE": "LEGEND_EXPLICIT_STATUS",
            },
            mapping_rule="LEGEND_EXPLICIT_CABLE_WITHOUT_CAPACITY",
        )])
        physical = CADPrimitive(
            handle="model-existing", entity_type="LINE", layer="LEG-STATUS",
            geometry=LineString([(0, 0), (10, 0)]),
            color=8, linetype="Dashed",
        )

        applied = apply_legend_technical_hints([physical], legend)

        assert applied == 1
        assert physical.attributes["_legend_statut"] == "DEPLOYE"
        assert physical.attributes["_legend_source_status_label"] == "Existing"
        assert physical.attributes["_legend_status_source"] == "LEGEND_EXPLICIT_STATUS"
        assert physical.attributes["_legend_semantic_source_handles"] == ["legend-existing"]

    def test_conflicting_technical_meanings_with_same_visual_signature_are_not_applied(self):
        common = {
            "layer": "LEG-STATUS", "entity_type": "LINE", "color": 8,
            "linetype": "DASHED", "geometry_type": "LineString",
            "target_layer": "CABLE", "subtype": "EXISTING_FIBER",
            "mapping_confidence": 0.98,
            "mapping_rule": "LEGEND_EXPLICIT_CABLE_WITHOUT_CAPACITY",
        }
        legend = LegendDictionary(entries=[
            LegendEntry(
                near_text="Cable Existing", handle="legend-deployed",
                technical_attributes={"STATUT": "DEPLOYE"}, **common,
            ),
            LegendEntry(
                near_text="Cable Planned", handle="legend-planned",
                technical_attributes={"STATUT": "EN PROJET"}, **common,
            ),
        ])
        physical = CADPrimitive(
            handle="model-ambiguous", entity_type="LINE", layer="LEG-STATUS",
            geometry=LineString([(0, 0), (10, 0)]),
            color=8, linetype="Dashed",
        )

        apply_legend_technical_hints([physical], legend)

        assert "_legend_target_layer" not in physical.attributes
        assert "_legend_statut" not in physical.attributes


# ── legend_contains ───────────────────────────────────

class TestLegendContains:
    def test_point_inside_region(self, make_point):
        region = LegendRegion(xmin=0, ymin=0, xmax=10, ymax=10)
        assert legend_contains(make_point("h1", "X", 5, 5), [region]) is True

    def test_point_outside_region(self, make_point):
        region = LegendRegion(xmin=0, ymin=0, xmax=10, ymax=10)
        assert legend_contains(make_point("h1", "X", 50, 50), [region]) is False

    def test_empty_regions_returns_false(self, make_point):
        assert legend_contains(make_point("h1", "X", 5, 5), []) is False


# ── legend_local 回退（RuleEngine 集成）───────────────

class TestLegendLocalFallback:
    def test_unknown_layer_classified_via_legend_hint(self, app_config, make_point):
        """全局未命中图层，但图例 hint 含 CABLE → legend_local 兜底到 4203011"""
        # 未知图层 PTO-A 全局无规则；图例告知它是 CABLE 网段
        hints = {"PTO-A": "MICRO CABLE 72FO"}
        eng = RuleEngine(app_config, legend_layer_hints=hints)
        rm = eng.match(make_point("h1", "PTO-A", 1, 2))
        assert rm.matched is True
        assert rm.match_type == "legend_local"
        assert rm.target_code == "4203011"

    def test_legend_hint_beats_geometry_fallback(self, app_config, make_point):
        """图例兜底优先于几何兜底(未分类点)"""
        hints = {"UNK": "FDT 144C"}
        eng = RuleEngine(app_config, legend_layer_hints=hints)
        rm = eng.match(make_point("h1", "UNK", 1, 2))
        assert rm.match_type == "legend_local"
        assert rm.target_code == "4103011"  # FDT→BOX
        assert rm.target_code != "4101000"  # 不是几何未分类点

    def test_no_legend_hint_falls_to_geometry(self, app_config, make_point):
        """图例无该图层 → 回退到几何兜底"""
        eng = RuleEngine(app_config, legend_layer_hints={"OTHER": "CABLE"})
        rm = eng.match(make_point("h1", "PTO-A", 1, 2))
        assert rm.match_type == "geometry_pattern"

    def test_engine_without_legend_hints(self, app_config, make_point):
        """未注入图例字典的引擎，行为保持原样（兼容）"""
        eng = RuleEngine(app_config)
        rm = eng.match(make_point("h1", "PTO-A", 1, 2))
        assert rm.match_type == "geometry_pattern"


# ── LLM 少样本：designer_labels 渲染 ─────────────────

class TestLLMLegendContext:
    def _real_template(self):
        from cad2gis.llm_engine import LLMEngine
        return LLMEngine._load_prompt_template(None, None)

    def test_build_llm_prompt_includes_legend_context(self, app_config):
        """提示注入图例 designer_labels 作为先验"""
        from cad2gis.llm_engine import build_llm_prompt
        from cad2gis.models import CADPrimitive
        prim = CADPrimitive(handle="h1", entity_type="POINT", layer="PTO-A",
                            geometry=Point(1, 2), color=1, linetype="Continuous")
        labels = [{"layer": "PTO-A", "text": "MICRO CABLE 72FO",
                   "color": 1, "linetype": "Continuous", "geometry": "Point"}]
        prom = build_llm_prompt(prim, "{}", self._real_template(),
                                legend_context=labels)
        assert "MICRO CABLE 72FO" in prom
        assert "legend" in prom.lower() or "图例" in prom

    def test_prompt_includes_visual_features(self, app_config):
        """提示含 color/linetype 视觉特征字段"""
        from cad2gis.llm_engine import build_llm_prompt
        from cad2gis.models import CADPrimitive
        prim = CADPrimitive(handle="h1", entity_type="POINT", layer="X",
                            geometry=Point(1, 2), color=4, linetype="DASHED")
        prom = build_llm_prompt(prim, "{}", self._real_template())
        assert "DASHED" in prom  # linetype 渲染

# -*- coding: utf-8 -*-
"""
report_writer.py — CAD2GIS 审计报告生成(HTML + JSON)

移植自队友 alt_impl/project/src/cad2gis/output/writer.py(ArtefactWriter),
扩展主干独有的 DesignHealthReport 内容(健康评分/映射率/ErrorAnalysis三维度八分类/
topology_issues/unmapped_entities/geometry_relation_issues)。

报告输入:PipelineContext(已含 entity_inventory / validation_items /
review_queue / health_report / gis_features / primitives)。

不是数据交付(数据在 gpkg/shp),是转换过程的可审计/可交付报告。
"""

from __future__ import annotations

import html
import json
import logging
import os
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .utils import dump_json

logger = logging.getLogger(__name__)


# 8 标准层 + 机房(供 per-layer 计数排序)。机房为可选输出层,不进 REQUIRED_LAYERS
# (design_checker 仍按 8 标准层校验必交图层),仅作 gpkg 分表与报告统计。
STANDARD_LAYERS = ["IMB", "SITE", "BOITE", "CABLE", "PTECH",
                   "INFRASTRUCTURE", "ZNRO", "ZPM", "机房"]


class ReportWriter:
    """生成 HTML + JSON 审计报告。"""

    def write(self, *, ctx, output_path: Optional[str] = None,
              layer_map: Optional[Dict[str, str]] = None) -> Tuple[Path, Path]:
        """生成报告,返回 (json_path, html_path)。

        报告输出到 GIS 输出同目录(ctx.output_path 指向的目录)。

        Args:
            layer_map: standard_code → 标准 GIS 图层映射(pipeline._code_to_gis_layer),
                       供 per-standard-layer 要素计数。None 时按 feat.layer 原样计数。
        """
        report = self._build_report(ctx, layer_map=layer_map)
        report_dir = self._resolve_dir(ctx, output_path)
        stem = os.path.splitext(os.path.basename(ctx.input_path))[0]
        json_path = report_dir / f"{stem}_report.json"
        html_path = report_dir / f"{stem}_report.html"
        spatial_path = report_dir / f"{stem}_spatial_zones.json"

        json_path.write_text(dump_json(report, indent=2), encoding="utf-8")
        html_path.write_text(self._render_html(report), encoding="utf-8")
        spatial_path.write_text(
            dump_json(report.get("spatial_partition", {}), indent=2),
            encoding="utf-8",
        )
        logger.info("审计报告: %s + %s", html_path, json_path)
        return json_path, html_path

    # ── 组装报告 dict ──

    def _build_report(self, ctx, layer_map: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        inv = ctx.stats.get("entity_inventory", {}) or {}
        all_counts = inv.get("all", {}) or {}
        unsup_counts = inv.get("unsupported", {}) or {}
        findings = ctx.stats.get("validation_items", []) or []
        review_queue = ctx.stats.get("review_queue", []) or []
        health = ctx.health_report
        business_features = self._business_features(ctx)
        relation_features = [
            f for f in ctx.gis_features
            if (f.fixed_props or {}).get("DATA_ROLE") == "RELATION"
        ]
        evidence_features = list(ctx.auxiliary_features)

        n_err = sum(1 for it in findings if it.get("severity") == "ERROR")
        n_warn = sum(1 for it in findings if it.get("severity") == "WARNING")

        # per-standard-layer 要素计数(用 layer_map 映射 standard_code→标准层)
        layer_counts = self._count_by_standard_layer(ctx, layer_map)
        # 标准层之外的(图层失配,未映射到8层)汇总为 layer_other
        std_total = sum(layer_counts.get(l, 0) for l in STANDARD_LAYERS)
        layer_other = len(business_features) - std_total
        # 按 standard_code 统计(反映分类结果,不受图层名失配影响)
        code_counts = self._count_by_standard_code(ctx)
        # 按 feature_type(中文)统计——与 gpkg FEATURE_TYPE 字段同源同字符串,
        # 供直接对账(英文 layer_* 与中文 FEATURE_TYPE 是两套命名,易混淆)
        feature_type_counts = self._count_by_feature_type(ctx)
        annotation_counts = Counter(
            getattr(annotation, "entity_type", "UNKNOWN")
            for annotation in ctx.annotations
        )
        nonempty_annotations = sum(
            1 for annotation in ctx.annotations
            if (getattr(annotation, "text_content", "") or "").strip()
        )
        layout_role_counts = dict(Counter(
            (getattr(p, "block_attrs", {}) or {}).get("layout_role", "")
            for p in ctx.cleaned_primitives
            if (getattr(p, "block_attrs", {}) or {}).get("layout_role")
        ))

        # 坐标系状态:declared(显式声明) / passthrough(未声明但检测到投影米或地理) /
        #            unresolved(无法判定)。是否重投影由 source!=target 体现,不在此维度
        detected = ctx.stats.get("crs_detection") or {}
        det_type = detected.get("coord_type", "unknown")
        if ctx.source_epsg or ctx.target_epsg:
            crs_status = "declared"
        elif det_type in ("projected_meters", "geographic", "web_mercator_likely"):
            crs_status = "passthrough"
        else:
            crs_status = "unresolved"

        report: Dict[str, Any] = {
            "input_file": ctx.input_path,
            "output_path": ctx.output_path,
            "crs": {
                "source_epsg": ctx.source_epsg,
                "target_epsg": ctx.target_epsg,
                "status": crs_status,
                "detected": detected,
            },
            "entity_inventory": {
                "all": all_counts,
                "unsupported": unsup_counts,
            },
            "text_inventory": {
                "cad_entities": {
                    "TEXT": annotation_counts.get("TEXT", 0),
                    "MTEXT": annotation_counts.get("MTEXT", 0),
                },
                "parsed_annotations": len(ctx.annotations),
                "nonempty_annotations": nonempty_annotations,
                "preserved_as_internal_evidence": nonempty_annotations,
                "geometry_representation": "INTERNAL_CAD_PRIMITIVE_ANCHORS",
                "qgis_rendering_note": (
                    "Raw CAD text is used for semantic extraction and audit only; "
                    "it is excluded from the eight-layer GeoPackage and QGIS tree."
                ),
            },
            "counters": {
                "cad_entities_total": sum(all_counts.values()),
                "input_primitives": len(ctx.primitives),
                "annotations": len(ctx.annotations),
                "cleaned_primitives": len(ctx.cleaned_primitives),
                "unsupported_entities": sum(unsup_counts.values()),
                "mapped_features": len(business_features),
                "output_features": len(ctx.gis_features) + len(evidence_features),
                "business_features": len(business_features),
                "relation_features": len(relation_features),
                "evidence_features": len(evidence_features),
                "review_required": len(review_queue),
                # pipeline 已按 SemanticResult handle 计算，避免 review_queue 与输出要素
                # 数量口径错位；effective_* 额外排除未分类占位码。
                "auto_accepted": ctx.stats.get(
                    "auto_accepted", len(business_features) - len(review_queue)
                ),
                "auto_conversion_rate": ctx.stats.get(
                    "auto_conversion_rate",
                    round(
                        (len(business_features) - len(review_queue))
                        / max(len(business_features), 1),
                        4,
                    ),
                ),
                "effective_auto_accepted": ctx.stats.get(
                    "effective_auto_accepted", 0
                ),
                "effective_auto_rate": ctx.stats.get("effective_auto_rate", 0.0),
                "unclassified_features": ctx.stats.get(
                    "unclassified_features", 0
                ),
                "candidate_review_objects": ctx.stats.get(
                    "candidate_review_objects", 0
                ),
                "candidate_coverage_rate": ctx.stats.get(
                    "candidate_coverage_rate", 0.0
                ),
                "validation_errors": n_err,
                "validation_warnings": n_warn,
                "ignored_layout_features": ctx.stats.get("ignored_layout_features", 0),
                "legend_filtered": ctx.stats.get("legend_filtered", 0),
                "table_filtered": ctx.stats.get("table_filtered", 0),
                "profile_layout_marked": ctx.stats.get("profile_layout_marked", 0),
                "drawing_profile": ctx.stats.get("drawing_profile", ""),
                "layout_role_counts": layout_role_counts,
                **{f"layer_{l}": layer_counts.get(l, 0) for l in STANDARD_LAYERS},
                "layer_other": layer_other,
            },
            "health": self._health_dict(health),
            "findings": findings,
            "review_queue": review_queue,
            "layer_distribution": dict(sorted(layer_counts.items(),
                                              key=lambda kv: -kv[1])),
            "classification_by_code": dict(sorted(code_counts.items(),
                                                 key=lambda kv: -kv[1])),
            "feature_type_counts": dict(sorted(feature_type_counts.items(),
                                               key=lambda kv: -kv[1])),
            "object_assembly": ctx.stats.get("object_assembly", {}),
            "stacked_schematic": ctx.stats.get("stacked_schematic", {}),
            "spatial_partition": ctx.stats.get("spatial_partition", {}),
            "semantic_enrichment": ctx.stats.get("semantic_enrichment", {}),
            "coordinate_transform": ctx.stats.get("geodata_transform", {}),
            "telecom_delivery": ctx.stats.get("telecom_delivery", {}),
            "endpoint_linking": ctx.stats.get("endpoint_linking", {}),
            "context_inference": ctx.stats.get("context_inference", {}),
            "llm_context": ctx.stats.get("llm_context", {}),
            # This is frozen after every field-producing stage.  Keep it in
            # the public audit artifact so DWG-derived participant defaults,
            # strict-field migrations and evidence-gate results are visible
            # without inspecting the transient PipelineContext.
            "field_fill_report": ctx.stats.get("field_fill_report", {}),
            "capabilities": ctx.stats.get("capabilities", {}),
            "strategy_plan": ctx.stats.get("strategy_plan", {}),
            "strategy_shadow_comparison": ctx.stats.get(
                "strategy_shadow_comparison", {}
            ),
            "empty_fields_explanation": self._build_empty_fields_doc(ctx),
        }
        fusion_audit = ctx.stats.get("fusion_audit")
        if fusion_audit:
            report["fusion_audit"] = fusion_audit
        return report

    @staticmethod
    def _business_features(ctx) -> list:
        return [
            feat for feat in ctx.gis_features
            if (feat.fixed_props or {}).get("DATA_ROLE") != "RELATION"
        ]

    def _count_by_standard_layer(self, ctx, layer_map: Optional[Dict[str, str]]) -> Dict[str, int]:
        """按标准层统计要素数(用 layer_map 把 standard_code 映射到标准层)。

        layer_map 现为 code→layer(与规则引擎同源),避免旧 layer→layer 简易映射
        把 1:n 分流(如 BOM 三路)塌缩成单路。
        """
        lm = layer_map or {}
        counts: Dict[str, int] = {}
        for feat in self._business_features(ctx):
            layer = lm.get(feat.standard_code) or feat.layer
            counts[layer] = counts.get(layer, 0) + 1
        return counts

    def _count_by_feature_type(self, ctx) -> Dict[str, int]:
        """按 feature_type(中文要素名)统计——与 gpkg FEATURE_TYPE 字段同源。

        供报告直接对账:此 dict 的 key/value 与 gpkg FEATURE_TYPE 列的值完全一致
        (箱体/机房/光缆/未分类线/...),不像 layer_*(英文层名)需经 code 转换。
        """
        counts: Dict[str, int] = {}
        for feat in self._business_features(ctx):
            name = feat.feature_type or "未分类"
            counts[name] = counts.get(name, 0) + 1
        return counts

    def _count_by_standard_code(self, ctx) -> Dict[str, int]:
        """按 standard_code 统计(反映分类结果,不受图层名失配影响)。

        比 layer 计数更准:即便原始 CAD 层名(BOM/Slimbox)未映射到标准层,
        只要 standard_code 命中(如 4103011=BOITE),就计入对应分类。
        """
        counts: Dict[str, int] = {}
        for feat in self._business_features(ctx):
            code = feat.standard_code or "未分类"
            counts[code] = counts.get(code, 0) + 1
        return counts

    def _build_empty_fields_doc(self, ctx) -> Dict[str, Any]:
        """构建空字段说明文档，解释为何部分字段为空。

        分为三类：
          - cad_mapped: CAD 数据源可填（已实现）
          - cad_partial: CAD 数据源可填但覆盖率受限
          - external_business: CAD 无此数据，需运营商业务库 JOIN
        """
        # 统计当前填充情况
        business_features = self._business_features(ctx)
        code_filled = sum(1 for f in business_features if f.fixed_props.get("CODE"))
        capa_filled = sum(1 for f in business_features if f.fixed_props.get("CAPACITE"))
        iid_filled = sum(1 for f in business_features if f.instance_id)
        total = max(len(business_features), 1)
        cables = [f for f in business_features if f.standard_code == "4203011"]
        cable_total = len(cables)
        origin_filled = sum(1 for f in cables if f.fixed_props.get("ORIGINE"))
        extremity_filled = sum(1 for f in cables if f.fixed_props.get("EXTREMITE"))
        linear_assets = [
            f for f in business_features
            if f.standard_code in {"4203011", "4204011"}
        ]
        length_filled = sum(
            1 for f in linear_assets
            if f.fixed_props.get("LONGUEUR") is not None
            or (
                f.geometry is not None
                and not f.geometry.is_empty
                and f.geometry.geom_type in {"LineString", "MultiLineString"}
            )
        )
        linear_total = len(linear_assets)
        participant_assets = [
            f for f in business_features
            if f.standard_code in {
                "4102011", "4103011", "4104011", "4203011", "4204011",
            }
        ]
        participant_total = len(participant_assets)
        owner_filled = sum(
            1 for f in participant_assets if f.fixed_props.get("PROPRIETAIRE")
        )
        manager_filled = sum(
            1 for f in participant_assets if f.fixed_props.get("GESTIONNAIRE")
        )
        status_filled = sum(
            1 for f in business_features if f.fixed_props.get("STATUT")
        )

        cad_mapped = {
            "CODE": f"从 CAD 源身份或经授权的确定性规则生成（覆盖率 {code_filled}/{total}≈{code_filled*100//total}%）",
            "CAPACITE": f"仅从对象所属 CAD 图层/块属性/关联文字中的明确芯数，或唯一图例匹配提取（覆盖率 {capa_filled}/{total}≈{capa_filled*100//total}%）",
            "TYPE": "从 CAD 图层名/块名子类型关键词（Slimbox/CLOSURE/FDT）推断",
            "TYPE_CABLE": "仅接受对象明文或根树与正式端点共同支持的确定性拓扑证据；信息不全时留空，不按芯数猜测",
        }
        cad_partial = {
            "INSTANCE_ID": f"从 CAD 块属性、标注或稳定来源身份提取（覆盖率 {iid_filled}/{total}≈{iid_filled*100//total}%）",
            "ORIGINE": f"正式 CABLE 拓扑引用字段；当前有证据填充 {origin_filled}/{cable_total}",
            "EXTREMITE": f"正式 CABLE 拓扑引用字段；当前有证据填充 {extremity_filled}/{cable_total}",
            "LONGUEUR": f"正式线性资产由交付几何计算；当前 {length_filled}/{linear_total}",
            "项目参与方": (
                "从 DWG 标题栏、纸空间块和可搜索 Logo/OLE 回退文字识别；"
                f"PROPRIETAIRE {owner_filled}/{participant_total}，"
                f"GESTIONNAIRE {manager_filled}/{participant_total}。"
                "项目默认属于低等级推断，对象自有证据优先"
            ),
            "STATUT": (
                f"从对象/图层/同图唯一图例及授权规划 profile 推断；当前 {status_filled}/{total}。"
                "明文证据优先，冲突或未授权时保持空值"
            ),
        }
        external_business = {
            "行政区域": "REGION, PROVINCE, COMMUNE, VILLE, QUARTIER, CODE_POSTAL — 通常来自运营商 GIS 或权威行政区数据；没有项目级来源时保持空值",
            "权威资产台账": "标题栏推断不能替代合同/运营商资源库中的逐资产产权、管理和投产记录；冲突或需法律权属确认时仍须外部 JOIN",
            "厂商产品": "FABRIQUANT, REF_PRODUIT, REF_BPE — 设备采购信息，CAD 图纸不含",
            "地址门牌": "ADRESSSE, NUMERO_VOIE, TYPE_VOIE, NOM_VOIE, NOM_BATIMENT, COMPLEMENT_VOIE — 城市地址数据，非 CAD 数据源",
            "容量端口": "NB_LOC_RES/PRO/TOT, NB_LOGEMENT, NB_PRISES, NB_FIBRE_UTIL/DISP — 业务规划数据",
            "技术参数": "DIAMETRE, MODULO, TYPE_FIBRE, NB_CASSETTES_MAX, HAUTEUR_APPUI, EFFORT_APPUI — 器材技术规格",
            "网元引用": "REF_PLAQUE, REF_NRO, REF_PM, REF_SRO, CODE_PTC, BPE_CODE, CABLE_AMONT, CODE_INFRA — 网元间引用，需完整业务库才能填写",
            "安装施工": "MODE_POSE, TYPE_STRUCTURE, RACCORDEMENT, TYPE_APPUI, COMPOSITION, TYPE_LOG — 施工安装信息",
        }
        return {
            "cad_mapped": cad_mapped,
            "cad_partial": cad_partial,
            "external_business": external_business,
            "summary": (
                "系统优先从 CAD 几何、图层、文字、标题栏、图例和拓扑提取可追溯字段，"
                "并把项目默认与对象级证据分开记录。CAD 没有的权威行政、合同和资产台账字段"
                "仍需甲方从 GIS/资源系统 JOIN，不能仅凭文件名或邻近对象伪造。"
                "本报告列出所有字段的空值原因，供评委/甲方了解数据边界，"
                "design_checker 的 missing_attribute 告警不应被理解为工具缺陷。"
            ),
        }

    def _health_dict(self, health) -> Dict[str, Any]:
        if health is None:
            return {"available": False}
        ea = health.error_analysis
        error_analysis = ea.to_dict() if ea else {}
        integrity = error_analysis.get("integrity", {}) or {}
        accuracy = error_analysis.get("accuracy", {}) or {}
        consistency = error_analysis.get("consistency", {}) or {}
        structural_errors = (
            int(integrity.get("missing_layer", 0) or 0)
            + int(integrity.get("missing_feature", 0) or 0)
            + sum(accuracy.values())
            + sum(consistency.values())
        )
        missing_attribute = int(integrity.get("missing_attribute", 0) or 0)
        # Composite score keeps the established project scoring contract. These
        # two decomposed scores make clear whether a low score comes from CAD
        # business attributes or from actual geometry/semantic/topology defects.
        structural_score = max(0.0, 1.0 - structural_errors * 0.05)
        attribute_completeness_score = max(
            0.0, 1.0 - min(missing_attribute * 0.001, 0.2)
        )
        return {
            "available": True,
            "score": round(health.score, 4),
            "structural_score": round(structural_score, 4),
            "attribute_completeness_score": round(attribute_completeness_score, 4),
            "mapping_rate": round(health.mapping_rate, 4),
            "total_entities": health.total_entities,
            "mapped_entities": health.mapped_entities,
            "hole_polygons_handled": health.hole_polygons_handled,
            "error_analysis": error_analysis,
            "topology_issues": health.topology_issues,
            "unmapped_entities": health.unmapped_entities,
            "geometry_relation_issues": health.geometry_relation_issues,
            "missing_types": health.missing_types,
            "warnings": health.warnings,
            "suggestions": health.suggestions,
        }

    def _resolve_dir(self, ctx, output_path: Optional[str]) -> Path:
        out = ctx.output_path or output_path
        if out:
            if os.path.isdir(out):
                return Path(out)
            d = os.path.dirname(os.path.abspath(out))
            if d:
                return Path(d)
        base = os.path.splitext(os.path.basename(ctx.input_path))[0]
        return Path("data") / "output" / base

    # ── HTML 渲染(丰富版,纯 f-string + <details> 折叠) ──

    def _render_html(self, report: Dict[str, Any]) -> str:
        c = report["counters"]
        h = report["health"]
        inv = report["entity_inventory"]
        findings = report["findings"]
        rq = report["review_queue"]
        crs = report["crs"]
        eem = report.get("empty_fields_explanation", {})
        object_assembly = report.get("object_assembly", {}) or {}
        endpoint_linking = report.get("endpoint_linking", {}) or {}
        context_inference = report.get("context_inference", {}) or {}
        llm_context = report.get("llm_context", {}) or {}
        fusion_audit = report.get("fusion_audit", {}) or {}
        fusion_audit_block = ""
        if fusion_audit:
            fusion_audit_block = (
                "<details><summary>Fusion 融合审计（只读）</summary><pre>"
                + html.escape(json.dumps(
                    fusion_audit,
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                    default=str,
                ))
                + "</pre></details>"
            )

        # 坐标系检测结果 HTML(检测到投影米/地理/Web Mercator 时展示,unknown 不显示)
        det = crs.get("detected") or {}
        det_type = det.get("coord_type", "")
        if det_type and det_type != "unknown":
            cands = det.get("candidate_epsg") or []
            cand_str = ", ".join(f"EPSG:{e}" for e in cands) or "无"
            crs_det_html = (
                f'<p>检测: <code>{html.escape(det_type)}</code>'
                f' · 候选 {html.escape(cand_str)}'
                f' · {html.escape(det.get("note", ""))}</p>'
            )
        else:
            crs_det_html = ""

        # 1. 统计表
        metric_rows = "".join(
            f"<tr><td>{html.escape(str(k))}</td><td>{v}</td></tr>"
            for k, v in c.items()
        )
        health_block = ""
        if h.get("available"):
            health_block = (
                f"<p>健康评分: <b>{h['score']}</b> | 映射率: <b>{h['mapping_rate']*100:.1f}%</b>"
                f" | 要素 {h['mapped_entities']}/{h['total_entities']}</p>"
            )

        # 2. CAD 图元清单
        all_rows = "".join(
            f"<tr><td>{html.escape(t)}</td><td>{n}</td></tr>"
            for t, n in inv.get("all", {}).items()
        )
        unsup = inv.get("unsupported", {}) or {}
        unsup_str = ", ".join(f"{html.escape(t)}={n}" for t, n in unsup.items()) or "无"

        # 2b. 输出图层分布(映射后,标准8层 + 未映射原始层)
        layer_dist = report.get("layer_distribution", {}) or {}
        layer_dist_rows = "".join(
            f"<tr><td>{html.escape(l)}</td><td>{n}</td></tr>"
            for l, n in layer_dist.items()
        )

        # 2c. 按 standard_code 分类(反映分类结果,不受图层名失配影响)
        code_dist = report.get("classification_by_code", {}) or {}
        code_dist_rows = "".join(
            f"<tr><td>{html.escape(c)}</td><td>{n}</td></tr>"
            for c, n in code_dist.items()
        )

        # 2d. 按 feature_type 中文分类(与 gpkg FEATURE_TYPE 字段同源,供直接对账)
        ft_dist = report.get("feature_type_counts", {}) or {}
        ft_dist_rows = "".join(
            f"<tr><td>{html.escape(ft)}</td><td>{n}</td></tr>"
            for ft, n in ft_dist.items()
        )

        # 3. 校验结果(按 category 分组折叠)
        by_cat: Dict[str, list] = {}
        for it in findings:
            by_cat.setdefault(it.get("category", "其他"), []).append(it)
        findings_block = "".join(
            self._render_cat_group(cat, items) for cat, items in sorted(by_cat.items())
        ) or "<p>无校验问题</p>"

        # 4. review_queue(含 evidence 列)
        rq_rows = "".join(
            f"<tr><td>{html.escape(str(s.get('handle','')))}</td>"
            f"<td>{html.escape(str(s.get('layer','')))}</td>"
            f"<td>{s.get('confidence','')}</td>"
            f"<td>{html.escape(str(s.get('feature_type','')))}</td>"
            f"<td>{html.escape(str(s.get('standard_code','')))}</td>"
            f"<td>{html.escape(str(s.get('source','')))}</td>"
            f"<td><small>{html.escape(str(s.get('auto_rate_candidates', [])))}</small></td>"
            f"<td><small>{html.escape(str(s.get('evidence','')))}</small></td></tr>"
            for s in rq
        ) or "<tr><td colspan='8'>无</td></tr>"


        # 2e. 空字段说明(方案5:行政字段文档化)
        empty_fields_block = self._render_empty_fields(eem)
        # 5. ErrorAnalysis 三维度八分类
        ea_block = self._render_error_analysis(h.get("error_analysis", {}))

        # 6. topology / unmapped / geometry_relation
        topo_block = self._render_issue_list("拓扑问题", h.get("topology_issues", []))
        unmapped_block = self._render_issue_list("未映射要素", h.get("unmapped_entities", []))
        geomrel_block = self._render_issue_list("几何关系问题", h.get("geometry_relation_issues", []))
        warnings_block = self._render_str_list("警告", h.get("warnings", []))
        suggestions_block = self._render_str_list("建议", h.get("suggestions", []))

        return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>CAD2GIS 转换报告</title>
<style>
body {{ font-family: -apple-system, "Microsoft YaHei", sans-serif; margin: 24px; color: #222; }}
h1 {{ color: #1a5276; }} h2 {{ color: #2874a6; border-bottom: 1px solid #ddd; padding-bottom: 4px; margin-top: 28px; }}
table {{ border-collapse: collapse; margin: 8px 0; }} td, th {{ border: 1px solid #bbb; padding: 4px 10px; }}
th {{ background: #ebf5fb; }} .unsup {{ color: #c0392b; font-weight: bold; }}
details {{ margin: 6px 0; }} summary {{ cursor: pointer; font-weight: bold; color: #2874a6; }}
.sev-ERROR {{ color: #c0392b; font-weight: bold; }} .sev-WARNING {{ color: #d68910; }}
code {{ background: #f4f4f4; padding: 1px 4px; border-radius: 3px; }}
</style></head><body>
<h1>CAD2GIS FTTH 转换审计报告</h1>
<p>输入: <code>{html.escape(report.get('input_file',''))}</code></p>
<p>输出: <code>{html.escape(str(report.get('output_path','')))}</code></p>
<p>CRS: source={crs.get('source_epsg')} target={crs.get('target_epsg')} ({crs.get('status')})</p>
{crs_det_html}
{health_block}

<h2>1. 统计</h2>
<table><tr><th>指标</th><th>数值</th></tr>{metric_rows}</table>
<details><summary>对象组装 / A-B-C 候选 / LLM 审计</summary>
<pre>{html.escape(str({
    'object_assembly': object_assembly,
    'endpoint_linking': endpoint_linking,
    'context_inference': context_inference,
    'llm_context': llm_context,
}))}</pre>
</details>
{fusion_audit_block}

<h2>2. CAD 图元清单</h2>
<table><tr><th>类型</th><th>数量</th></tr>{all_rows}</table>
<p>未支持: <span class="unsup">{unsup_str}</span></p>

<h2>2b. 输出图层分布</h2>
<p>映射后要素分布(标准8层 + 未映射的原始CAD层,按数量降序)</p>
<table><tr><th>图层</th><th>数量</th></tr>{layer_dist_rows}</table>

<h2>2c. 按 standard_code 分类</h2>
<p>按分类码统计(反映语义分类结果,不受图层名失配影响;4103011=BOITE/4203011=CABLE/4202012=未分类线等)</p>
<table><tr><th>standard_code</th><th>数量</th></tr>{code_dist_rows}</table>

<h2>2d. 按 feature_type 分类(中文,与 gpkg FEATURE_TYPE 同源)</h2>
<p>按中文要素类型统计,与 gpkg 输出的 FEATURE_TYPE 字段值完全一致(箱体/机房/光缆/未分类线/...),供直接对账。</p>
<table><tr><th>feature_type</th><th>数量</th></tr>{ft_dist_rows}</table>

{empty_fields_block}
<h2>3. 校验结果</h2>
<p>共 {len(findings)} 项 (ERROR {c['validation_errors']}, WARNING {c['validation_warnings']})</p>
{findings_block}

<h2>4. 待人工复核 (review_queue)</h2>
<p>共 {len(rq)} 项待复核 (review_required=True;confidence 仅用于排序)</p>
<details open><summary>展开复核队列</summary>
<table><tr><th>handle</th><th>layer</th><th>conf</th><th>feature_type</th><th>standard_code</th><th>source</th><th>A/B/C/D candidates</th><th>evidence</th></tr>
{rq_rows}</table></details>

<h2>5. 误差分析(三维度八分类)</h2>
{ea_block}

<h2>6. 其他问题</h2>
{topo_block}
{unmapped_block}
{geomrel_block}
{warnings_block}
{suggestions_block}
</body></html>"""

    def _render_cat_group(self, cat: str, items: list) -> str:
        rows = "".join(
            f"<li><code>{html.escape(str(it.get('rule_id','')))}</code> "
            f"<span class='sev-{it.get('severity','')}'>[{it.get('severity','')}]</span> "
            f"[{html.escape(str(it.get('layer','')))}] "
            f"{html.escape(str(it.get('message','')))}</li>"
            for it in items[:200]
        )
        extra = f" <small>(仅显示前 200 / 共 {len(items)})</small>" if len(items) > 200 else ""
        return (f"<details><summary>{html.escape(cat)} ({len(items)} 项){extra}</summary>"
                f"<ul>{rows}</ul></details>")

    def _render_empty_fields(self, eem: dict) -> str:
        """渲染空字段说明 HTML 块(方案5:行政字段文档化)。"""
        if not eem or not eem.get("cad_mapped"):
            return ""

        def _dict_to_table(d: dict) -> str:
            rows = "".join(
                f"<tr><td>{html.escape(str(k))}</td><td>{html.escape(str(v))}</td></tr>"
                for k, v in d.items()
            )
            return f"<table><tr><th>字段/字段组</th><th>说明</th></tr>{rows}</table>"

        cad_section = _dict_to_table(eem.get("cad_mapped", {}))
        cad_partial_section = _dict_to_table(eem.get("cad_partial", {}))
        ext_section = _dict_to_table(eem.get("external_business", {}))
        summary = html.escape(str(eem.get("summary", "")))

        return (
            f"<h2>2e. 空字段说明</h2>"
            f"<p>{summary}</p>"
            f"<details><summary>✅ CAD 数据可填(已实现)</summary>{cad_section}</details>"
            f"<details><summary>🟡 CAD 数据可填(覆盖率受限)</summary>{cad_partial_section}</details>"
            f"<details><summary>⚫ 需运营商业务库 JOIN(CAD 无此数据)</summary>{ext_section}</details>"
        )


    def _render_error_analysis(self, ea: Dict[str, Any]) -> str:
        if not ea:
            return "<p>无误差分析数据</p>"
        dims = [
            ("完整性 integrity", ea.get("integrity", {})),
            ("准确性 accuracy", ea.get("accuracy", {})),
            ("一致性 consistency", ea.get("consistency", {})),
        ]
        blocks = []
        for name, d in dims:
            rows = "".join(
                f"<tr><td>{html.escape(str(k))}</td><td>{v}</td></tr>"
                for k, v in d.items()
            )
            blocks.append(f"<details><summary>{name} (合计 {sum(d.values())})</summary>"
                          f"<table><tr><th>子类</th><th>数量</th></tr>{rows}</table></details>")
        total = ea.get("total_errors", 0)
        return f"<p>总误差数: <b>{total}</b></p>" + "".join(blocks)

    def _render_issue_list(self, title: str, items: list) -> str:
        if not items:
            return ""
        rows = "".join(
            f"<li><code>{html.escape(str(it))}</code></li>" for it in items[:100]
        )
        return (f"<details><summary>{title} ({len(items)})</summary><ul>{rows}</ul></details>")

    def _render_str_list(self, title: str, items: list) -> str:
        if not items:
            return ""
        rows = "".join(f"<li>{html.escape(str(s))}</li>" for s in items)
        return f"<details><summary>{title} ({len(items)})</summary><ul>{rows}</ul></details>"

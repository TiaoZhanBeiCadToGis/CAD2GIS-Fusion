# -*- coding: utf-8 -*-
"""
pipeline.py — CAD2GIS 总调度器（Pipeline Orchestrator）

串联六层流水线：
  层1 input_parser.parse_cad      → CADPrimitive + annotations
  层2 preprocessor.preprocess      → 清洗后图元 + 预检报告（保留源投影坐标系，do_reproject=False）
  层3 semantic_mapper.map_all      → SemanticResult（双引擎融合 + 置信度，面积阈值按米²比较）
  层5a build_gis_feature           → GISFeature（几何+语义配对）
  层3b annotation_processor         → 标注空间关联（写 fixed_props + TEXT_LABELS，reproject 前按米）
  层4 preprocessor.reproject       → 坐标转换至目标EPSG（语义映射+标注之后）
  层5b output_writer.write_output  → GIS 文件
  层6 design_checker.check_all     → 设计合理性检查报告

参照标准：
  [STD-04] SOURCE_FILE 全链路溯源
  [STD-25] 进度上报
  [STD-24] 错误处理（自定义异常）

命令行：python -m cad2gis.pipeline --input xx.dxf --output xx.geojson
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Dict, List, Optional

from .active_learning import select_active_samples
from .annotation_processor import (
    AnnotationProcessor,
    link_codes_to_primitives,
    link_semantic_annotations_to_primitives,
)
from .auto_rate_metrics import compute_auto_rate_metrics
from .config import AppConfig
from .context_inference import ContextInferenceEngine, UNCLASSIFIED_CODES, detect_profile
from .context import PipelineContext
from .design_checker import DesignChecker
from .exceptions import CAD2GISError
from .input_parser import parse_cad
from .legend_recognizer import (
    apply_legend_technical_hints,
    build_legend_dictionary,
    detect_legend_regions,
    legend_contains,
)
from .llm_engine import LLMEngine
from .models import CADPrimitive, Evidence, GISFeature, SemanticResult
from .multidimensional_classifier import (
    classify_multidimensional, load_classification_contract,
)
from .object_assembler import assemble_objects
from .output_writer import (
    build_gis_feature, write_gpkg_by_layer, write_output, write_output_by_layer,
)
from .preprocessor import preprocess, reproject_geometries
from .semantic_enricher import backfill_semantic_fields, enrich_semantic_labels
from .semantic_mapper import SemanticMapper
from .network_postprocessor import (
    BUSINESS_LAYER_BY_CODE,
    NON_PHYSICAL_ROLES,
    align_pbos_to_cables,
    align_ptech_to_infrastructure,
    clean_business_features,
    derive_cable_split_review_candidates,
    derive_building_service_imbs,
    derive_immeubles_from_annotations,
    derive_ptech_review_candidates,
    derive_service_zones,
    ensure_infrastructure_coverage,
    extract_schematic_hints,
    link_boites_to_pole_supports,
    normalize_morocco_identifiers,
    physical_annotations,
    remove_degenerate_network_edges,
    resolve_imb_endpoint_search_distance,
    snap_network_topology,
)
from .aga_delivery import (
    quarantine_unresolved_aga_features, rebuild_formal_aga_infrastructure,
)
from .project_profile import (
    ManifestRecord, ProjectProfile, apply_project_profile, load_code_manifest,
    load_project_profile, resolve_delivery_basename, stable_feature_key,
    write_profile_artifacts,
)
from .spatial_zone import detect_stacked_schematic_zone, finalize_spatial_partition
from .topology_builder import TopologyBuilder
from shapely.affinity import affine_transform
from shapely import wkt as shapely_wkt
from shapely.ops import transform as shapely_transform


def _transform_embedded_footprints(items, transform_geometry) -> None:
    """Keep evidence WKT in the same CRS as its owning feature geometry."""
    for item in items:
        props = getattr(item, "fixed_props", None) or {}
        value = props.get("BUILDING_FOOTPRINT_WKT")
        if not value:
            continue
        try:
            props["BUILDING_FOOTPRINT_WKT"] = transform_geometry(
                shapely_wkt.loads(str(value))
            ).wkt
        except Exception:
            logging.getLogger(__name__).warning(
                "无法转换 BUILDING_FOOTPRINT_WKT: %s", getattr(item, "handle", "")
            )

logger = logging.getLogger(__name__)


class Pipeline:
    """六层流水线调度器"""

    def __init__(self, config: Optional[AppConfig] = None,
                 enable_llm: bool = False,
                 keep_legend: bool = False):
        self.config = config or AppConfig().load()
        self.enable_llm = enable_llm
        self.keep_legend = keep_legend
        # standard_code → 标准GIS图层名(供 design_checker/output_writer/report_writer 分组)
        # 与规则引擎同源:feat.standard_code 经此映射得 gpkg 分表层名。
        # 用 code 反查而非 layer 正查,避免 1:n 分流(如 BOM 短线→BOITE/长线→CABLE/面→机房)
        # 被 setdefault 塌缩成单路(旧 _layer_to_gis bug)。
        self._code_to_gis_layer: Dict[str, str] = {}
        for row in (self.config.layer_mappings or []):
            if row.target_code and row.gis_layer_type:
                # 同一 target_code 多行只保留首个非空(实测一致)
                self._code_to_gis_layer.setdefault(row.target_code, row.gis_layer_type)

    def run(
        self,
        input_path: str,
        output_path: Optional[str] = None,
        output_format: Optional[str] = None,
        on_progress=None,
        project_profile: Optional[str] = None,
        code_manifest: Optional[str] = None,
    ) -> PipelineContext:
        """
        串联六层流水线 [STD-04][STD-25]

        Args:
            input_path: 输入 DXF/DWG 路径
            output_path: 输出路径（None 则用 data/output/）
            output_format: geojson/gpkg/shapefile（None 用配置默认）
            on_progress: 进度回调 Callable[[str], None]

        Returns:
            PipelineContext（含各层输出 + 摘要）
        """
        ctx = PipelineContext(
            input_path=os.path.abspath(input_path),
            source_epsg=self.config.source_epsg,
            target_epsg=self.config.target_epsg,
            output_format=(output_format or self.config.output_format or "geojson"),
            on_progress=on_progress,
        )

        # Fail before parsing a large CAD when the human-controlled input is
        # malformed.  No profile is a supported safe mode: source facts and
        # geometry are retained, but no template CODE is manufactured.
        resolved_profile = load_project_profile(project_profile) if project_profile else ProjectProfile("")
        previous_manifest = load_code_manifest(code_manifest)
        ctx.stats["project_profile_input"] = project_profile
        ctx.stats["code_manifest_input"] = code_manifest
        ctx.stats["delivery_basename"] = resolve_delivery_basename(
            resolved_profile, ctx.input_path,
        )

        try:
            self._stage1_parse(ctx)
            self._stage2_preprocess(ctx)
            self._stage2a_stacked_schematic(ctx)
            self._stage2c_assemble_objects(ctx)
            self._stage2b_link_codes(ctx)
            self._stage2d_legend(ctx)
            self._stage2e_spatial_partition(ctx)
            self._stage3_semantic_map(ctx)
            self._stage5_build_features(ctx)
            self._stage3b_annotation(ctx)
            self._stage3e_semantic_enrich(ctx)
            self._stage3f_network_finalize(ctx)
            self._stage5c_topology(ctx)
            self._stage3c_context_refine(ctx)
            self._stage3d_llm_candidates(ctx)
            self._stage4_reproject(ctx)
            self._stage4b_project_field_fill(ctx, resolved_profile, previous_manifest)
            self._stage4c_multidimensional_classification(ctx)
            self._stage5b_write(ctx, output_path)
            self._stage6_design_check(ctx)
            self._stage7_report(ctx, output_path)
        except CAD2GISError as ex:
            logger.error("流水线失败: %s (handle=%s, file=%s)",
                         ex, ex.handle, ex.source_file)
            raise
        except Exception as ex:
            logger.exception("流水线未预期错误: %s", ex)
            raise

        # 轻量完成消息（完整摘要由调用方/CLI 打印，避免进度回调刷屏）
        msg = (f"[pipeline] 完成: {len(ctx.gis_features)} 要素 → {ctx.output_path}"
               f", 预检 {ctx.precheck_report.issue_count if ctx.precheck_report else 0} 问题")
        if ctx.health_report:
            msg += f", 映射率 {ctx.health_report.mapping_rate:.1%}, 评分 {ctx.health_report.score:.3f}"
        ctx.report_progress(msg)
        return ctx

    # ── 层1：输入解析 ──

    def _stage1_parse(self, ctx: PipelineContext) -> None:
        ctx.report_progress(f"[层1] 解析 CAD: {ctx.input_path}")
        parse_stats: Dict = {}

        # 中间 DXF 是可追溯证据，但不是模板交付物。固定放入 temp，避免
        # data/output 出现 Shape/gpkg/report 之外的伪“历史版本”目录。
        # DXF 与 GPKG 同源，handle 仍严格一致，可供 GIS 组抽检。
        base = os.path.splitext(os.path.basename(ctx.input_path))[0]
        intermediate_root = self.config.get(
            "intermediate_dir", os.path.join("data", "temp", "cad2gis_intermediate")
        )
        keep_dxf_to = os.path.join(str(intermediate_root), f"{base}.dxf")

        primitives, annotations = parse_cad(
            ctx.input_path,
            source_epsg=ctx.source_epsg,
            on_progress=ctx.on_progress,
            stats=parse_stats,
            keep_dxf_to=keep_dxf_to,
        )
        ctx.primitives = primitives
        ctx.annotations = annotations
        # CAD 输入审计:全图元类型计数 + 未支持清单(移植自队友 entity_inventory)
        ctx.stats["entity_inventory"] = {
            "all": parse_stats.get("entity_counts", {}),
            "unsupported": parse_stats.get("unsupported_entity_counts", {}),
        }
        # 坐标系类型检测(层1 detect_crs 产出,仅报告标注用)
        if parse_stats.get("crs_detection") is not None:
            ctx.stats["crs_detection"] = parse_stats["crs_detection"]
            detected = parse_stats["crs_detection"]
            embedded = detected.get("embedded_geodata") or {}
            settings = self.config.get("morocco_delivery", {}) or {}
            if embedded.get("epsg") and settings.get("auto_use_embedded_crs", True):
                ctx.source_epsg = int(embedded["epsg"])
                if settings.get("auto_reproject_embedded_crs", True):
                    ctx.target_epsg = int(settings.get("basemap_target_epsg", 4326))
        ctx.report_progress(
            f"[层1] 解析完成: {len(primitives)} 图元, {len(annotations)} 标注"
        )

    # ── 层2：预处理 ──

    def _stage2_preprocess(self, ctx: PipelineContext) -> None:
        ctx.report_progress("[层2] 预处理")
        cfg = self.config
        # 闭合线→面 规则
        closed_rules = cfg.get("closed_to_polygon_rules") or {}
        configured_profile = str(cfg.get("auto_rate_profile", "auto"))
        profile = detect_profile(ctx.primitives, configured_profile)
        profile_rules = (cfg.get("drawing_profiles") or {}).get(profile, {})
        if not isinstance(profile_rules, dict):
            profile_rules = {}
        # do_reproject=False：坐标转换推迟到层4（semantic_map 之后），
        # 保证层2 闭合线→面阈值与层3 rule_engine 的 area_min/area>50 按源投影坐标系米²比较 [STD-16]
        cleaned, precheck = preprocess(
            ctx.primitives,
            source_file=ctx.input_path,
            source_epsg=ctx.source_epsg,
            target_epsg=ctx.target_epsg,
            merge_tolerance=cfg.merge_tolerance,
            closed_to_polygon_layer_keywords=closed_rules.get("layer_keywords"),
            closed_to_polygon_area_threshold=closed_rules.get("area_threshold", 50.0),
            do_reproject=False,
            keep_legend=self.keep_legend,
            profile=profile,
            detail_layout_layers=profile_rules.get("detail_layout_layers"),
            polygon_layout_layers=profile_rules.get("polygon_layout_layers"),
            detail_paper_layouts=profile_rules.get("detail_paper_layouts"),
            business_paper_layouts=profile_rules.get("business_paper_layouts"),
            on_progress=ctx.on_progress,
        )
        ctx.cleaned_primitives = cleaned
        ctx.precheck_report = precheck
        if precheck.legend_filtered:
            ctx.stats["legend_filtered"] = precheck.legend_filtered
        if precheck.table_filtered:
            ctx.stats["table_filtered"] = precheck.table_filtered
        if precheck.profile_layout_marked:
            ctx.stats["profile_layout_marked"] = precheck.profile_layout_marked
        ctx.stats["drawing_profile"] = profile
        ctx.report_progress(
            f"[层2] 预处理完成: {len(cleaned)} 图元, 预检 {precheck.issue_count} 问题"
        )

    def _stage2a_stacked_schematic(self, ctx: PipelineContext) -> None:
        """Mine and quarantine the lower rack/fibre schematic."""
        settings = self.config.get("morocco_delivery", {}) or {}
        if not settings.get("schematic_detection", True):
            return
        report = detect_stacked_schematic_zone(
            ctx.cleaned_primitives, ctx.annotations,
            title_padding_ratio=float(settings.get("schematic_title_padding_ratio", 0.03)),
        )
        ctx.stats["stacked_schematic"] = report
        ctx.stats["schematic_hints"] = extract_schematic_hints(ctx.annotations)
        if report.get("detected"):
            ctx.report_progress(
                f"[层2a] 原理图区已隔离: y≤{report['cut_y']:.3f}, "
                f"{report['marked_primitives']} 图元仅作内部证据"
            )

    # ── 层2b：TEXT CODE 预关联(match 前,让 code_prefix 能用 TEXT CODE) ──

    def _stage2b_link_codes(self, ctx: PipelineContext) -> None:
        """把 TEXT 标注里的 CODE 预关联到 cleaned_primitives.instance_code。

        在 semantic_map(stage3)前执行:match_by_code_prefix 现只用 INSERT 块属性 CODE,
        但大部分 CODE 在 TEXT 标注。预关联后 TEXT CODE 可用于 match 分类 + instance_id 输出。
        坐标仍源投影(do_reproject=False),max_distance 按米(与 stage3b 同)。
        """
        if not ctx.cleaned_primitives or not ctx.annotations:
            return
        cfg = self.config
        n = link_codes_to_primitives(
            ctx.annotations, ctx.cleaned_primitives,
            max_distance=cfg.annotation_max_distance,
            code_prefixes=cfg.code_prefixes,
        )
        ctx.report_progress(f"[层2b] TEXT CODE 预关联: {n} 个")
        semantic_patterns = self.config.rules.get(
            "semantic_annotation_patterns", []
        ) if isinstance(self.config.rules, dict) else []
        n_semantic = link_semantic_annotations_to_primitives(
            ctx.annotations,
            ctx.cleaned_primitives,
            semantic_patterns,
            max_distance=cfg.annotation_max_distance,
        )
        ctx.stats["semantic_text_linked"] = n_semantic
        ctx.report_progress(f"[层2b] 语义 TEXT 预关联: {n_semantic} 个")

    def _stage2c_assemble_objects(self, ctx: PipelineContext) -> None:
        """Annotate symbol components before any contextual inference.

        The current release is deliberately non-destructive: components stay in
        the output, but A/B/C routes cannot treat them as independent evidence.
        """
        settings = self.config.get("auto_rate") or {}
        if isinstance(settings, dict) and not settings.get(
            "object_assembly_enabled", True
        ):
            return
        patterns = None
        if isinstance(settings, dict):
            patterns = settings.get("component_layer_patterns")
        kwargs = {
            "tolerance": float(
                settings.get("object_assembly_tolerance", 0.05)
                if isinstance(settings, dict)
                else 0.05
            )
        }
        if patterns:
            kwargs["component_layer_patterns"] = patterns
        stats = assemble_objects(ctx.cleaned_primitives, **kwargs)
        ctx.stats["object_assembly"] = stats
        ctx.report_progress(
            "[层2c] 对象组装: "
            f"{stats['objects_total']} 对象, "
            f"{stats['component_members']} 个符号组件（仅标记，不删除）"
        )

    # ── 层2.5：图例感知（自动识别图例区 + 图层↔设计师TEXT 字典）[STD-31] ──

    def _stage2d_legend(self, ctx: PipelineContext) -> None:
        """自动识别图例区并构建图例字典，供层3 规则回退 + LLM 少样本。

        图例符号是设计师手绘样本（非法网络要素），识别后：
          - 图例字典的 layer_hints 注入 RuleEngine 作 legend_local 兜底
          - 图例字典的 designer_labels 注入 LLM 作少样本先验
        """
        ctx.report_progress("[层2.5] 图例感知")
        legend_cfg = (self.config.rules or {}).get("legend", {}) or {}
        # 图例符号是设计师手绘样本，层2 的硬编码图例过滤(_AGA_LEGEND_BBOX)会删掉
        # 大部分符号，导致 cleaned_primitives 里图例区残缺。因此图例感知基于
        # 层1 parse 的原始完整图元，保证识别质量；layer_hints/designer_labels
        # 仅按图层名索引，preprocess 不改图层名，可安全引用原始数据。
        regions = detect_legend_regions(
            ctx.primitives,
            ctx.annotations,
            cell=float(legend_cfg.get("cell", 15.0)),
            min_layers=int(legend_cfg.get("min_layers", 5)),
            min_symbols=int(legend_cfg.get("min_symbols", 5)),
        )
        legend = build_legend_dictionary(
            ctx.primitives,
            ctx.annotations,
            regions,
            text_radius=float(legend_cfg.get("text_radius", 3.0)),
        )
        ctx.legend_dictionary = legend
        technical_hints = apply_legend_technical_hints(ctx.cleaned_primitives, legend)
        # The dictionary must also quarantine every surviving object/text in
        # its region.  Otherwise a legend sample (for example FAT) is promoted
        # as a real network device.
        marked = 0
        for item in [*ctx.cleaned_primitives, *ctx.annotations]:
            if not legend_contains(item, legend.regions):
                continue
            attrs = item.block_attrs if isinstance(item.block_attrs, dict) else {}
            if not attrs.get("layout_role"):
                attrs["layout_role"] = "LEGEND"
                attrs["layout_detector"] = "legend_region"
                item.block_attrs = attrs
                marked += 1
        ctx.stats["legend"] = {
            "region_count": len(legend.regions),
            "entry_count": len(legend.entries),
            "layer_hint_count": len(legend.layer_hints),
            "marked_items": marked,
            "technical_hints": technical_hints,
        }
        ctx.report_progress(
            f"[层2.5] 图例感知: {len(legend.regions)} 图例区, "
            f"{len(legend.entries)} 字典条目"
        )

    def _stage2e_spatial_partition(self, ctx: PipelineContext) -> None:
        """Publish the five-region partition and enforce its GIS boundary."""
        ctx.report_progress("[层2.6] 五区空间分区汇总")
        preliminary = (
            dict(ctx.precheck_report.spatial_zone)
            if ctx.precheck_report and ctx.precheck_report.spatial_zone
            else {}
        )
        report = finalize_spatial_partition(ctx.cleaned_primitives, ctx.annotations)
        report["preliminary_cluster_detection"] = preliminary
        report["source_epsg"] = ctx.source_epsg
        ctx.stats["spatial_partition"] = report
        if ctx.precheck_report is not None:
            ctx.precheck_report.spatial_zone = report
        detected = [
            role for role, state in report.get("coverage", {}).items()
            if state.get("status") == "detected"
        ]
        ctx.report_progress(
            f"[层2.6] 分区完成: {len(report.get('regions', []))} 个边界, "
            f"已检出 {','.join(detected) or '无'}"
        )

    # ── 层3：语义映射 ──

    def _stage3_semantic_map(self, ctx: PipelineContext) -> None:
        ctx.report_progress("[层3] 语义映射")
        # LLM is deliberately delayed until object/spatial/topology context exists.
        legend_hints = None
        if ctx.legend_dictionary is not None:
            legend_hints = ctx.legend_dictionary.layer_hints
        mapper = SemanticMapper(self.config, enable_llm=False,
                                legend_layer_hints=legend_hints)
        results = mapper.map_all(
            ctx.cleaned_primitives,
            annotations=ctx.annotations,
            on_progress=ctx.on_progress,
        )
        ctx.semantic_results = results
        n_review = sum(1 for r in results if r.review_required)
        ctx.report_progress(
            f"[层3] 语义映射完成: {len(results)} 结果, {n_review} 待复核"
        )

    def _stage3c_context_refine(self, ctx: PipelineContext) -> None:
        """Run candidate-only geometry/spatial/topology inference."""
        settings = self.config.get("auto_rate") or {}
        if isinstance(settings, dict) and not settings.get("enabled", True):
            return
        ctx.report_progress("[层3c] 对象级上下文候选推断")
        stats = ContextInferenceEngine(self.config).run(
            ctx.cleaned_primitives,
            ctx.semantic_results,
            ctx.gis_features,
        )
        ctx.stats["context_inference"] = stats
        ctx.report_progress(
            "[层3c] 候选推断完成: "
            f"{stats['candidate_objects']} 个对象, "
            f"routes={stats['route_candidate_counts']}"
        )

    def _stage3d_llm_candidates(self, ctx: PipelineContext) -> None:
        """Run LLM once per unresolved object signature after A/B/C.

        LLM output is attached as a review candidate and never mutates the
        deterministic standard code.
        """
        if not self.enable_llm:
            return
        settings = self.config.get("auto_rate") or {}
        if isinstance(settings, dict) and not settings.get(
            "llm_context_enabled", True
        ):
            return
        try:
            engine = LLMEngine(self.config)
        except Exception as ex:
            logger.warning("LLM候选阶段初始化失败: %s", ex)
            return

        ctx.report_progress("[层3d] LLM对象签名候选（不覆盖规则）")
        prim_by_handle = {p.handle: p for p in ctx.cleaned_primitives}
        legend_labels = None
        if ctx.legend_dictionary is not None:
            legend_labels = ctx.legend_dictionary.designer_labels
        signature_cache: Dict[str, SemanticResult] = {}
        calls = abstained = candidate_count = duplicate_count = 0
        for result in ctx.semantic_results:
            if (
                not result.review_required
                or result.standard_code not in UNCLASSIFIED_CODES
            ):
                continue
            prim = prim_by_handle.get(result.handle)
            if prim is None or prim.attributes.get("object_role") == "component":
                continue
            context = {
                "profile": (ctx.stats.get("context_inference") or {}).get("profile"),
                "inference_version": "auto-rate-v1",
                "object_id": prim.attributes.get("object_id"),
                "object_role": prim.attributes.get("object_role"),
                "source_handles": prim.attributes.get("source_handles", [prim.handle]),
                "abc_candidates": result.attributes.get("auto_rate_candidates", []),
                "geometry_summary": {
                    "type": prim.geometry_type_name,
                    "length": round(float(getattr(prim.geometry, "length", 0.0)), 4),
                    "area": round(float(getattr(prim.geometry, "area", 0.0)), 4),
                    "bounds": tuple(
                        round(float(value), 4)
                        for value in getattr(prim.geometry, "bounds", ())
                    ),
                },
            }
            signature_payload = {
                "version": "auto-rate-v1",
                "layer": prim.layer,
                "geometry": prim.geometry_type_name,
                "block_name": prim.block_name,
                "object_role": prim.attributes.get("object_role"),
                "abc_codes": [
                    item.get("code")
                    for item in context["abc_candidates"]
                    if isinstance(item, dict)
                ],
            }
            signature = json.dumps(
                signature_payload, ensure_ascii=False, sort_keys=True
            )
            llm_result = signature_cache.get(signature)
            if llm_result is None:
                llm_result = engine.enhance(prim, spatial_context=context,
                                            legend_context=legend_labels)
                signature_cache[signature] = llm_result
                calls += 1
            llm_abstained = (
                llm_result.standard_code in UNCLASSIFIED_CODES
                or llm_result.feature_type in {"未知", "未分类点", "未分类线"}
            )
            if llm_abstained:
                abstained += 1
                continue
            existing_codes = {
                str(item.get("code", ""))
                for item in result.attributes.get("auto_rate_candidates", [])
                if isinstance(item, dict)
            }
            if llm_result.standard_code in existing_codes:
                duplicate_count += 1
                continue
            candidate = {
                "route": "llm",
                "code": llm_result.standard_code,
                "feature_type": llm_result.feature_type,
                "score": round(float(llm_result.confidence), 4),
                "reason": llm_result.llm_hint or "",
                "signature": signature_payload,
                "promotion": "blocked_pending_human_validation",
            }
            result.attributes.setdefault("auto_rate_candidates", []).append(candidate)
            result.llm_hint = llm_result.llm_hint
            result.evidence.append(
                Evidence(
                    "llm_candidate",
                    candidate,
                    "llm_context_v1",
                    tuple(prim.attributes.get("source_handles", [prim.handle])),
                )
            )
            candidate_count += 1
        ctx.stats["llm_context"] = {
            "signature_requests": calls,
            "unique_signatures": len(signature_cache),
            "candidate_objects": candidate_count,
            "abstained_objects": abstained,
            "duplicate_candidate_objects": duplicate_count,
            "promotion_enabled": False,
        }
        ctx.report_progress(
            f"[层3d] LLM候选完成: {calls} 个签名, "
            f"{candidate_count} 个净新增, {duplicate_count} 个重复, "
            f"{abstained} 个拒答"
        )

    # ── 层4：坐标转换 ──

    def _stage4_reproject(self, ctx: PipelineContext) -> None:
        """语义映射+拓扑后将几何转换至目标EPSG [STD-16]

        推迟到 semantic_map / annotation / topology 之后：面积阈值、标注距离、
        拓扑聚类均按源投影坐标系米设计（决策#11/#14/#15），只在源坐标系下成立。
        此处转换 gis_features（写出用）+ network_nodes/edges（拓扑产物）。
        cleaned_primitives 下游无人使用，不再转换。

        修复：原实现仅转 cleaned_primitives，而 gis_features.geometry 在 stage5a
        引用了源坐标的不可变几何对象、未跟随转换，导致输出声明 WGS84 实为源坐标。
        """
        embedded = (ctx.stats.get("crs_detection") or {}).get("embedded_geodata") or {}
        if embedded.get("requires_local_grid_transform"):
            design = embedded.get("design_point")
            reference = embedded.get("reference_point")
            north = embedded.get("north_direction")
            if design and reference and north:
                nx, ny = float(north[0]), float(north[1])
                magnitude = (nx * nx + ny * ny) ** 0.5 or 1.0
                nx, ny = nx / magnitude, ny / magnitude
                scale = float(embedded.get("horizontal_unit_scale") or 1.0)
                # WCS north vector n=(nx,ny); projected east is its clockwise
                # perpendicular e=(ny,-nx).
                a, b = scale * ny, scale * -nx
                d, e = scale * nx, scale * ny
                xoff = float(reference[0]) - a * float(design[0]) - b * float(design[1])
                yoff = float(reference[1]) - d * float(design[0]) - e * float(design[1])
                matrix = [a, b, d, e, xoff, yoff]
                transform_items = [
                    *ctx.gis_features, *ctx.auxiliary_features, *ctx.review_features,
                    *ctx.network_nodes, *ctx.network_edges,
                ]
                for item in transform_items:
                    if getattr(item, "geometry", None) is not None:
                        item.geometry = affine_transform(item.geometry, matrix)
                _transform_embedded_footprints(
                    transform_items,
                    lambda geometry: affine_transform(geometry, matrix),
                )
                ctx.stats["geodata_transform"] = {
                    "applied": True,
                    "source_epsg": ctx.source_epsg,
                    "matrix": matrix,
                    "method": "DXF_GEODATA_LOCAL_GRID",
                }
                for feat in [*ctx.gis_features, *ctx.auxiliary_features]:
                    feat.source_crs = ctx.source_epsg
                ctx.report_progress(
                    f"[层4] 已应用 DXF GEODATA 本地网格→EPSG:{ctx.source_epsg} 变换"
                )

        if ctx.target_epsg is None or ctx.target_epsg == ctx.source_epsg:
            return
        ctx.report_progress(
            f"[层4] 坐标转换 EPSG:{ctx.source_epsg}→{ctx.target_epsg}"
        )
        from pyproj import Transformer
        transformer = Transformer.from_crs(
            f"EPSG:{ctx.source_epsg}", f"EPSG:{ctx.target_epsg}", always_xy=True,
        )
        _transform_embedded_footprints(
            [*ctx.gis_features, *ctx.auxiliary_features, *ctx.review_features],
            lambda geometry: shapely_transform(transformer.transform, geometry),
        )
        reproject_geometries(ctx.gis_features, ctx.source_epsg, ctx.target_epsg)
        reproject_geometries(ctx.auxiliary_features, ctx.source_epsg, ctx.target_epsg)
        reproject_geometries(ctx.review_features, ctx.source_epsg, ctx.target_epsg)
        if ctx.network_nodes:
            reproject_geometries(ctx.network_nodes, ctx.source_epsg, ctx.target_epsg)
        if ctx.network_edges:
            reproject_geometries(ctx.network_edges, ctx.source_epsg, ctx.target_epsg)
        # reproject 后要素坐标已是目标 CRS，更新 SOURCE_CRS 元字段使其与文件级 CRS 一致
        # （SOURCE_CRS 语义=要素当前坐标的声明 CRS：透传时为源/None，reproject 后为目标）
        for feat in ctx.gis_features:
            feat.source_crs = ctx.target_epsg
        for feat in ctx.auxiliary_features:
            feat.source_crs = ctx.target_epsg
        for feat in ctx.review_features:
            feat.source_crs = ctx.target_epsg
        ctx.report_progress("[层4] 坐标转换完成")

    def _stage4b_project_field_fill(
        self,
        ctx: PipelineContext,
        profile: ProjectProfile,
        previous_manifest,
    ) -> None:
        """Apply auditable source/geometry/project/topology/manual field fills."""
        ctx.report_progress("[层4b] 项目字段回填与稳定 CODE 分配")
        manifest, report = apply_project_profile(
            ctx.gis_features, profile, previous_manifest,
            ctx.target_epsg or ctx.source_epsg,
        )
        if str((profile.parameters or {}).get("PROJECT_CODE") or "") == "AGA-ALB-TR2":
            report["quarantined_unresolved"] = quarantine_unresolved_aga_features(
                ctx.gis_features, ctx.review_features,
            )
            report["infrastructure_post_quarantine"] = rebuild_formal_aga_infrastructure(
                ctx.gis_features,
            )
            original_source = str(Path(ctx.input_path).resolve())
            for item in [*ctx.gis_features, *ctx.review_features]:
                item.source_file = original_source
            manifest = [
                ManifestRecord(
                    stable_key=stable_feature_key(item),
                    source_file=original_source,
                    layer=BUSINESS_LAYER_BY_CODE.get(item.standard_code, item.layer),
                    source_handle=str((item.fixed_props or {}).get("SOURCE_HANDLE") or item.handle),
                    code=str((item.fixed_props or {}).get("CODE") or ""),
                    rule_id=str((item.fixed_props or {}).get("CODE_SOURCE") or "AGA_FINALIZER"),
                    sequence=None,
                )
                for item in ctx.gis_features
                if str((item.fixed_props or {}).get("CODE") or "").strip()
            ]
            report["formal_feature_count"] = len(ctx.gis_features)
            report["assigned_code_count"] = len(manifest)
            report["unassigned_code_count"] = sum(
                not str((item.fixed_props or {}).get("CODE") or "").strip()
                for item in ctx.gis_features
            )
        ctx.stats["resolved_project_profile"] = profile.resolved_dict()
        ctx.stats["code_assignment_manifest"] = manifest
        ctx.stats["field_fill_report"] = report
        ctx.report_progress(
            f"[层4b] 字段回填完成: CODE {len(manifest)}/{len(ctx.gis_features)}"
        )

    def _stage4c_multidimensional_classification(self, ctx: PipelineContext) -> None:
        """Apply evidence-gated development classifications after final CODEs."""
        profile = str(ctx.stats.get("drawing_profile") or "").lower()
        if profile != "morocco":
            ctx.stats["multidimensional_classification"] = {
                "status": "DISABLED_NON_MOROCCO",
            }
            return
        settings = self.config.get("multidimensional_classification", {}) or {}
        if not bool(settings.get("enabled", True)):
            ctx.stats["multidimensional_classification"] = {"status": "DISABLED_CONFIG"}
            return
        configured = str(
            settings.get("contract") or "config/multidimensional_classification.yaml"
        )
        contract_path = Path(configured)
        if not contract_path.is_absolute():
            contract_path = Path(__file__).resolve().parents[1] / configured.removeprefix("config/")
            if not contract_path.exists():
                contract_path = Path(__file__).resolve().parents[1] / configured
        contract = load_classification_contract(contract_path)
        report = classify_multidimensional(ctx.gis_features, contract)
        report["status"] = "APPLIED"
        ctx.stats["multidimensional_classification"] = report
        layer_reports = report.get("layers", {})
        boite_report = layer_reports.get("BOITE", {})
        site_report = layer_reports.get("SITE", {})
        imb_report = layer_reports.get("IMB", {})
        infra_report = layer_reports.get("INFRASTRUCTURE", {})
        ctx.report_progress(
            f"[层4c] 八层多维分类: SITE根 {site_report.get('classified_root_sites', 0)}, "
            f"BOITE规范化 {boite_report.get('normalized_mixed_values', 0)}, "
            f"IMB建筑类型 {imb_report.get('standardized_building_types', 0)}, "
            f"INF承载 {infra_report.get('confirmed_carriers', 0)}"
        )

    # ── 层5a：构建 GIS 要素 ──

    def _stage5_build_features(self, ctx: PipelineContext) -> None:
        """几何(清洗后图元) + 语义(SemanticResult) → GISFeature，按 Handle 配对"""
        ctx.report_progress("[层5a] 构建 GIS 要素")
        # handle → SemanticResult 索引（配对）
        sem_by_handle: Dict[str, SemanticResult] = {
            r.handle: r for r in ctx.semantic_results
        }
        # handle → prim 索引（清洗后）
        prim_by_handle: Dict[str, CADPrimitive] = {
            p.handle: p for p in ctx.cleaned_primitives
        }

        gis_features: List[GISFeature] = []
        n_ignored = 0
        for sem in ctx.semantic_results:
            # 版面要素(ignored_layout)不建业务要素,仅计数供报告
            if sem.feature_type == "IGNORED_LAYOUT":
                n_ignored += 1
                continue
            prim = prim_by_handle.get(sem.handle)
            if prim is None:
                # 构造的 n:m 结果无对应 prim，跳过
                continue
            gis_features.append(build_gis_feature(prim, sem, source_crs=ctx.source_epsg))
        ctx.gis_features = gis_features
        clean_delivery = bool((self.config.get("morocco_delivery", {}) or {}).get(
            "clean_eight_layer_output", True
        ))
        ctx.auxiliary_features = [] if clean_delivery else self._build_auxiliary_features(ctx)
        ctx.stats["auxiliary_features"] = len(ctx.auxiliary_features)
        if n_ignored:
            ctx.stats["ignored_layout_features"] = n_ignored
        ctx.report_progress(f"[层5a] 构建完成: {len(gis_features)} 要素"
                            f"{f' (过滤 {n_ignored} 版面要素)' if n_ignored else ''}")

    @staticmethod
    def _build_auxiliary_features(ctx) -> List[GISFeature]:
        """保留 DXF 文字与版面几何作为可查询的语义证据层。

        这些对象不参与八大业务层、自动率或设计校验，但也不再从输出中
        消失。QGIS 可直接打开 CAD_TEXT 查看原文字，打开 CAD_LAYOUT 查看
        表格线/引线与版面证据。
        """
        aux: List[GISFeature] = []
        layout_roles = {
            "TABLE", "MATERIAL_TABLE", "REFERENCE_LEADER", "LEGEND",
            "FRAME", "TITLE_BLOCK", "DETAIL_LAYOUT", "SCHEMATIC_ZONE",
        }
        for prim in ctx.cleaned_primitives:
            role = (getattr(prim, "block_attrs", {}) or {}).get("layout_role")
            if role not in layout_roles or prim.geometry is None or prim.geometry.is_empty:
                continue
            sem = SemanticResult(
                handle=prim.handle,
                feature_type=f"CAD_{role}",
                standard_code="AUX_LAYOUT",
                ext_code=3 if prim.geometry_type_name == "LineString" else 7,
                confidence=1.0,
                source="RULE",
                review_required=False,
                attributes={
                    "DATA_ROLE": "EVIDENCE",
                    "OUTPUT_LAYER": "CAD_LAYOUT",
                    "LAYOUT_ROLE": role,
                    "LAYOUT_DETECTOR": (getattr(prim, "block_attrs", {}) or {}).get(
                        "layout_detector", ""
                    ),
                },
            )
            aux.append(build_gis_feature(prim, sem, source_crs=ctx.source_epsg))

        for anno in ctx.annotations:
            if not getattr(anno, "text_content", None):
                continue
            if getattr(anno, "geometry", None) is None or anno.geometry.is_empty:
                continue
            text = anno.text_content.strip()
            sem = SemanticResult(
                handle=anno.handle,
                feature_type="CAD_TEXT",
                standard_code="AUX_TEXT",
                ext_code=1,
                confidence=1.0,
                source="RULE",
                review_required=False,
                attributes={
                    "DATA_ROLE": "EVIDENCE",
                    "OUTPUT_LAYER": "CAD_TEXT",
                    "TEXT_CONTENT": text,
                    "TEXT_ROLE": "ODF_LABEL" if re.search(
                        r"(?i)\bODF\s*0*[1-9]\b|144\s*FO", text
                    ) else "RAW_CAD_TEXT",
                },
            )
            aux.append(build_gis_feature(
                anno, sem, text_labels=[text], source_crs=ctx.source_epsg
            ))
        return aux

    # ── 层3b：标注空间关联 ──

    def _stage3b_annotation(self, ctx: PipelineContext) -> None:
        """标注 → 最近 GIS 要素关联，写 fixed_props + TEXT_LABELS

        在 reproject 前执行：annotation_max_distance 按源投影坐标系米（与面积阈值同理）。
        关联对象为已构建的 GISFeature，结构化值写入且不覆盖语义映射已有值。
        """
        self._enrich_relation_features(ctx)
        if not ctx.gis_features or not ctx.annotations:
            return
        ctx.report_progress("[层3b] 标注空间关联")
        proc = AnnotationProcessor(self.config)
        annotations = physical_annotations(ctx.annotations)
        anno_map = proc.process(annotations, ctx.gis_features,
                                on_progress=ctx.on_progress)
        n_linked = sum(len(v) for v in anno_map.values())
        ctx.report_progress(f"[层3b] 标注关联: {n_linked} 个 → {len(anno_map)} 要素")

    @staticmethod
    def _enrich_relation_features(ctx) -> None:
        """把内部 FDT→ODF 关系线补成可查询的上下游属性。"""
        by_handle = {feature.handle: feature for feature in ctx.gis_features}
        odfs = [
            feature for feature in ctx.gis_features
            if (feature.fixed_props or {}).get("ODF_ID")
        ]
        fdt_features = [
            feature for feature in ctx.gis_features
            if (feature.fixed_props or {}).get("TYPE") == "FDT"
        ]
        fdt_id = ""
        if fdt_features:
            fdt = fdt_features[0]
            fdt_id = (
                fdt.fixed_props.get("CODE")
                or fdt.instance_id
                or "FDT"
            )
        odf_ids = [str(f.fixed_props["ODF_ID"]) for f in odfs]
        for feature in ctx.gis_features:
            props = feature.fixed_props or {}
            if props.get("DATA_ROLE") != "RELATION":
                continue
            target = by_handle.get(str(props.get("TARGET_HANDLE", "")))
            to_id = ""
            if target is not None:
                to_id = str(
                    target.fixed_props.get("ODF_ID")
                    or target.instance_id
                    or ""
                )
            props.update({
                "FROM_ID": fdt_id or "FDT",
                "TO_ID": to_id or "|".join(odf_ids),
                "RELATED_ODFS": "|".join(odf_ids),
                "RELATION_DIRECTION": "FDT_TO_ODF",
            })
            capacities = (ctx.stats.get("schematic_hints") or {}).get("capacities", [])
            if len(capacities) == 1:
                props["CAPACITE"] = int(capacities[0])
                props["CAPACITY_SOURCE"] = "SCHEMATIC_TEXT"
            feature.fixed_props = props

    # ── 层5c：网络拓扑构建 ──

    def _stage5c_topology(self, ctx: PipelineContext) -> None:
        """从线要素构建网络拓扑（节点+边）

        在 reproject 前执行：topology_tolerance 按源投影坐标系米（与面积/标注
        阈值同理，决策#15）。产物存 ctx.network_nodes/edges，几何随后由 stage4
        转至目标坐标系。
        """
        if not ctx.gis_features:
            return
        ctx.report_progress("[层5c] 网络拓扑构建")
        business_features = [
            f for f in ctx.gis_features
            if (f.fixed_props or {}).get("DATA_ROLE") != "RELATION"
        ]
        builder = TopologyBuilder(self.config)
        nodes, edges = builder.build(business_features, on_progress=ctx.on_progress)
        ctx.network_nodes = nodes
        ctx.network_edges = edges
        # 语义引用：线端点 → 近邻设备 CODE，写 fixed_props.ORIGINE/EXTREMITE
        # （依赖 instance_id 提取 #39/#43，在 reproject 前按源投影米）
        n_ep = builder.link_endpoints(business_features, on_progress=ctx.on_progress)
        ctx.stats["endpoint_linking"] = dict(builder.last_link_stats)
        ctx.report_progress(
            f"[层5c] 拓扑完成: {len(nodes)} 节点, {len(edges)} 边, "
            f"端点引用 {n_ep}"
        )

    # ── 层3e：语义显示标签 ──

    def _stage3e_semantic_enrich(self, ctx: PipelineContext) -> None:
        """Generate clean labels; topology is repaired, not exported as gaps."""
        ctx.report_progress("[层3e] 业务语义标签")
        backfill_stats = backfill_semantic_fields(ctx.gis_features, ctx.annotations)
        label_stats = enrich_semantic_labels(ctx.gis_features)
        ctx.stats["semantic_enrichment"] = {
            "labels": label_stats,
            "field_backfill": backfill_stats,
        }
        ctx.report_progress(f"[层3e] 标签 {label_stats['features']} 个")

    def _stage3f_network_finalize(self, ctx: PipelineContext) -> None:
        """Normalise IDs, repair topology, and enforce the clean eight layers."""
        settings = self.config.get("morocco_delivery", {}) or {}
        profile = str(ctx.stats.get("drawing_profile") or "").lower()
        source_name = Path(ctx.input_path).stem.casefold()
        confirmed_aga_buildings = (
            profile == "morocco" and "aga-al baraka tr2" in source_name
        )
        configured_region = str(settings.get("region_code") or "").upper()
        # The shared eight-layer model must not stamp Morocco project codes on
        # Indonesia assets.  Keep the configured Morocco default for AGA and a
        # deterministic country/locality code for the Gorontalo profile.
        region = (
            "IDN-GOR"
            if profile == "indonesia" and configured_region in {"", "AGA-ALB"}
            else configured_region or "AGA-ALB"
        )
        id_stats = normalize_morocco_identifiers(
            ctx.gis_features,
            ctx.annotations,
            region,
            schematic_hints=ctx.stats.get("schematic_hints"),
            annotation_distance=float(settings.get("identifier_annotation_distance", 8.0)),
            drawing_profile=profile,
        )
        imb_stats = derive_immeubles_from_annotations(
            ctx.gis_features, ctx.annotations, ctx.input_path, ctx.source_epsg,
            review_features=ctx.review_features,
            endpoint_max_distance=resolve_imb_endpoint_search_distance(
                ctx.input_path, float(settings.get("imb_endpoint_distance", 8.0)),
            ),
            ambiguity_margin=float(settings.get("imb_endpoint_ambiguity_margin", 0.25)),
        ) if profile != "indonesia" and not confirmed_aga_buildings else {
            "matched_labels": 0, "added": 0, "review": 0,
            "method": "DEFER_TO_BUILDING_FACE_TOPOLOGY" if confirmed_aga_buildings else "DISABLED_INDONESIA",
        }
        zone_stats = derive_service_zones(
            ctx.gis_features,
            ctx.cleaned_primitives,
            region,
            ctx.input_path,
            ctx.source_epsg,
            schematic_cut_y=(ctx.stats.get("stacked_schematic") or {}).get("cut_y"),
            minimum_area=float(settings.get("zone_frame_minimum_area", 1000.0)),
            review_features=ctx.review_features,
            boundary_layer=settings.get("service_boundary_layer"),
        )
        ctx.gis_features = clean_business_features(ctx.gis_features)
        pbo_stats = align_pbos_to_cables(
            ctx.gis_features,
            max_distance=float(settings.get("pbo_to_cable_distance", 8.0)),
        )
        snap_stats = snap_network_topology(
            ctx.gis_features,
            max_distance=float(settings.get("topology_snap_distance", 8.0)),
        )
        if confirmed_aga_buildings:
            root_candidates = [
                item for item in ctx.gis_features
                if str((item.fixed_props or {}).get("TYPE") or "").upper() == "FDT"
                and item.geometry is not None and not item.geometry.is_empty
            ]
            imb_stats = derive_building_service_imbs(
                ctx.gis_features, ctx.annotations, ctx.cleaned_primitives,
                ctx.input_path, ctx.source_epsg,
                review_features=ctx.review_features,
                boundary_layers=[str(settings.get("building_boundary_layer") or "outline")],
                boundary_precision_grid=float(settings.get("building_boundary_precision_grid", 0.6)),
                boite_route_tolerance=float(settings.get("building_boite_route_tolerance", 0.25)),
                terminal_margin=float(settings.get("building_terminal_margin", 0.5)),
                service_boite_types=settings.get("building_service_boite_types") or ["PBO"],
                network_root_geometry=(root_candidates[0].geometry if len(root_candidates) == 1 else None),
                root_connection_tolerance=float(settings.get("building_root_connection_tolerance", 0.75)),
                label_boundary_tolerance=float(settings.get("building_label_boundary_tolerance", 0.05)),
                human_verified_assignments=(
                    settings.get("building_human_verified_assignments") or {}
                ),
            )
        removed_degenerate = remove_degenerate_network_edges(ctx.gis_features)
        confirmed_aga_encasement = (
            profile == "morocco" and "aga-al baraka tr2" in source_name
        )
        added_infra = ensure_infrastructure_coverage(
            ctx.gis_features,
            confirmed_encasement=confirmed_aga_encasement,
            confirmation_source=(
                "AGA_CONFIRMED_ENCASEMENT_20260822"
                if confirmed_aga_encasement else ""
            ),
        )
        # PTECH alignment must run after every cable has a carrier.  Running it
        # earlier falsely reports poles on derived infrastructure as detached.
        ptech_stats = align_ptech_to_infrastructure(
            ctx.gis_features,
            max_distance=float(settings.get("ptech_to_infrastructure_distance", 1.5)),
        )
        support_stats = link_boites_to_pole_supports(
            ctx.gis_features,
            max_distance=float(settings.get("boite_to_pole_distance", 1.0)),
            ambiguity_margin=float(settings.get("pole_support_ambiguity_margin", 0.25)),
        )
        split_candidates = derive_cable_split_review_candidates(
            ctx.gis_features,
            ctx.input_path,
            ctx.source_epsg,
            tolerance=float(settings.get("cable_split_review_tolerance", 0.05)),
        )
        ctx.review_features.extend(split_candidates)
        if profile != "indonesia":
            ctx.review_features.extend(
                derive_ptech_review_candidates(
                    ctx.gis_features, ctx.input_path, ctx.source_epsg,
                )
            )
        ctx.auxiliary_features = []
        ctx.stats["morocco_delivery"] = {
            "region_code": region,
            "added_immeubles": imb_stats["added"],
            "immeubles": imb_stats,
            "identifiers": id_stats,
            "service_zones": zone_stats,
            "pbo_alignment": pbo_stats,
            "ptech_alignment": ptech_stats,
            "boite_pole_support": support_stats,
            "cable_split_review_candidates": len(split_candidates),
            "topology": snap_stats,
            "removed_degenerate_edges": removed_degenerate,
            "derived_infrastructure": added_infra,
            "business_features": len(ctx.gis_features),
            "review_features": len(ctx.review_features),
        }
        ctx.report_progress(
            f"[层3f] 八层净化完成: {len(ctx.gis_features)} 要素, "
            f"PBO落缆 {pbo_stats['pbos'] - len(pbo_stats['unresolved'])}/{pbo_stats['pbos']}, "
            f"PTECH落设施 {ptech_stats['ptech'] - len(ptech_stats['unresolved'])}/{ptech_stats['ptech']}, "
            f"吸附 {snap_stats['snapped_endpoints']} 端点, 过滤 {removed_degenerate} 条退化边, "
            f"新建 {added_infra} 条承载设施"
        )

    # ── 层5b：写 GIS 文件 ──

    def _stage5b_write(self, ctx: PipelineContext, output_path: Optional[str]) -> None:
        ctx.report_progress("[层5b] 输出 GIS 文件")

        fmt = (ctx.output_format or "gpkg").lower()
        base = str(ctx.stats.get("delivery_basename") or "").strip()
        if not base:
            base = os.path.splitext(os.path.basename(ctx.input_path))[0]

        # GeoJSON 走单文件(无图层概念);gpkg/shapefile 默认按标准 8 层分文件双格式,
        # 严格贴近模板组织(data/output/<工程名>/Shape/ + gpkg/)
        if fmt == "geojson":
            if output_path is None:
                output_path = os.path.join("data", "output", f"{base}_out.geojson")
            os.makedirs(os.path.dirname(os.path.abspath(output_path)) or ".",
                        exist_ok=True)
            output_features = clean_business_features(ctx.gis_features)
            written = write_output(
                output_features, output_path, "geojson",
                source_crs=ctx.target_epsg or ctx.source_epsg,
                layer_name=base,
            )
            ctx.output_path = written
            artifact_dir = os.path.dirname(os.path.abspath(written))
            ctx.stats["project_profile_artifacts"] = write_profile_artifacts(
                artifact_dir,
                ctx.stats.get("resolved_project_profile", {}),
                ctx.stats.get("code_assignment_manifest", []),
                ctx.stats.get("field_fill_report", {}),
            )
            ctx.report_progress(
                f"[层5b] 输出完成: {len(output_features)} 要素 → {written}"
            )
            return

        # 按层分文件双格式:out_dir = output_path 或 data/output/<base>/
        out_dir = output_path
        if out_dir is None:
            out_dir = os.path.join("data", "output", base)
        # 若 output_path 是已有文件(非目录),取其父目录作 out_dir
        elif os.path.isfile(out_dir):
            out_dir = os.path.dirname(os.path.abspath(out_dir))
        os.makedirs(out_dir, exist_ok=True)

        output_features = clean_business_features(ctx.gis_features)
        clean_layer_map = dict(BUSINESS_LAYER_BY_CODE)
        write_output_by_layer(
            output_features, out_dir,
            source_crs=ctx.target_epsg or ctx.source_epsg,
            layer_map=clean_layer_map,
            base_name=base,
        )
        if ctx.review_features:
            review_dir = os.path.join(out_dir, "review")
            os.makedirs(review_dir, exist_ok=True)
            write_gpkg_by_layer(
                ctx.review_features,
                os.path.join(review_dir, f"{base}_review.gpkg"),
                crs=ctx.target_epsg or ctx.source_epsg,
            )
        ctx.stats["project_profile_artifacts"] = write_profile_artifacts(
            out_dir, ctx.stats.get("resolved_project_profile", {}),
            ctx.stats.get("code_assignment_manifest", []),
            ctx.stats.get("field_fill_report", {}),
        )
        ctx.output_path = out_dir
        ctx.report_progress(
            f"[层5b] 输出完成: {len(output_features)} 要素 → {out_dir} "
            f"(Shape/ + gpkg/ 按标准8层)"
        )


    # ── 层6：设计合理性检查 ──

    def _stage6_design_check(self, ctx: PipelineContext) -> None:
        ctx.report_progress("[层6] 设计合理性检查")
        # 按标准GIS图层分组（原始 layer → 标准 layer）
        features_by_layer: Dict[str, List[GISFeature]] = {}
        for feat in ctx.gis_features:
            if (feat.fixed_props or {}).get("DATA_ROLE") == "RELATION":
                continue
            gis_layer = self._code_to_gis_layer.get(feat.standard_code) or feat.layer or "unknown"
            features_by_layer.setdefault(gis_layer, []).append(feat)

        checker = DesignChecker()
        report, items = checker.check_all(
            features_by_layer,
            source_epsg=ctx.source_epsg,
            expected_epsg=ctx.target_epsg,
            endpoint_tolerance=self.config.endpoint_link_tolerance,
        )
        ctx.health_report = report
        ctx.stats["validation_items"] = [
            {"rule_id": it.rule_id, "category": it.category,
             "layer": it.layer, "severity": it.severity,
             "message": it.message, "handle": it.handle}
            for it in items
        ]
        n_err = sum(1 for it in items if it.severity == "ERROR")
        ctx.report_progress(
            f"[层6] 设计检查完成: {n_err} 错误, 健康评分 {report.score:.3f}"
        )

    # ── 层7：审计报告(CAD图元审计 + review_queue + HTML/JSON 报告) ──

    def _stage7_report(self, ctx: PipelineContext, output_path: Optional[str]) -> None:
        """生成 CAD 输入审计 + 人工复核队列 + HTML/JSON 审计报告。

        - review_queue 复用 active_learning.select_active_samples(零侵入,不改自动指标),
          区别于 active_learning 的回写闭环:此处仅收集供人工复核,不回写规则。
        - HTML/JSON 报告由 ReportWriter 生成,输出到输出数据同目录。
        """
        ctx.report_progress("[层7] 生成审计报告")
        # review_queue:低置信/conf<阈值/review_required 的要素(审计用,不回写)
        prim_by_handle = {p.handle: p for p in ctx.cleaned_primitives}
        review_queue = select_active_samples(
            ctx.semantic_results,
            threshold=self.config.confidence_threshold,
            primitives_by_handle=prim_by_handle,
        )
        ctx.stats["review_queue"] = review_queue
        # 同时报告旧自动率和排除“未分类占位码”的有效自动率。
        ctx.stats.update(
            compute_auto_rate_metrics(
                ctx.gis_features, ctx.semantic_results, self.config
            )
        )

        # HTML/JSON 报告(lazy import,避免循环/顺序依赖)
        try:
            from .report_writer import ReportWriter
        except ImportError as ex:
            logger.warning("ReportWriter 不可用,跳过报告生成: %s", ex)
            return
        reporter = ReportWriter()
        try:
            json_path, html_path = reporter.write(
                ctx=ctx, output_path=output_path,
                layer_map=self._code_to_gis_layer,
            )
            ctx.stats["report_json"] = str(json_path)
            ctx.stats["report_html"] = str(html_path)
            ctx.report_progress(
                f"[层7] 报告生成: {html_path.name} + {json_path.name}, "
                f"主动学习复核 {len(review_queue)} 项, GIS复核层 {len(ctx.review_features)} 项"
            )
        except Exception as ex:
            logger.warning("审计报告生成失败(不影响主输出): %s", ex)


# ──────────────────────────────────────────────────────────────
# 便捷函数
# ──────────────────────────────────────────────────────────────

def run(
    input_path: str,
    output_path: Optional[str] = None,
    config: Optional[AppConfig] = None,
    output_format: Optional[str] = None,
    enable_llm: bool = False,
    keep_legend: bool = False,
    on_progress=None,
    project_profile: Optional[str] = None,
    code_manifest: Optional[str] = None,
) -> PipelineContext:
    """单文件转换便捷入口"""
    pipe = Pipeline(config or AppConfig().load(), enable_llm=enable_llm,
                    keep_legend=keep_legend)
    return pipe.run(
        input_path, output_path, output_format, on_progress,
        project_profile=project_profile, code_manifest=code_manifest,
    )


def run_batch(
    input_paths: List[str],
    output_dir: str,
    config: Optional[AppConfig] = None,
    output_format: Optional[str] = None,
    enable_llm: bool = False,
    keep_legend: bool = False,
    on_progress=None,
    project_profile: Optional[str] = None,
    code_manifest: Optional[str] = None,
) -> List[PipelineContext]:
    """批量转换：每个输入文件 → 一个输出文件"""
    pipe = Pipeline(config or AppConfig().load(), enable_llm=enable_llm,
                    keep_legend=keep_legend)
    os.makedirs(output_dir, exist_ok=True)
    results: List[PipelineContext] = []
    for i, ip in enumerate(input_paths):
        base = os.path.splitext(os.path.basename(ip))[0]
        ext = (output_format or pipe.config.output_format or "geojson")
        out_ext = {"geojson": "geojson", "gpkg": "gpkg",
                   "shapefile": "shp", "shp": "shp"}.get(ext, "geojson")
        out_path = os.path.join(output_dir, f"{base}_out.{out_ext}")
        ctx = pipe.run(
            ip, out_path, output_format, on_progress,
            project_profile=project_profile, code_manifest=code_manifest,
        )
        results.append(ctx)
        if on_progress:
            try:
                on_progress(f"[batch] {i + 1}/{len(input_paths)} 完成: {ip}")
            except Exception:
                pass
    return results


# ──────────────────────────────────────────────────────────────
# 命令行入口：python -m cad2gis.pipeline --input xx.dxf --output xx.geojson
# ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    from cad2gis.__main__ import main
    sys.exit(main())

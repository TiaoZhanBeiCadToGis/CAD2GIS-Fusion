"""End-to-end, rule-first CAD to FTTH GIS conversion pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable

from cad2gis.contracts import ConversionRecord, PipelineResult
from cad2gis.domain.ftth import FTTHMapper, FTTHProfile, FTTHTopologyBuilder, FTTHValidator
from cad2gis.ingest import CADReader
from cad2gis.llm import OpenAICompatibleResolver, resolve_unresolved_candidates
from cad2gis.normalize import PreflightNormalizer, TextAssociator
from cad2gis.output import ArtifactWriter
from cad2gis.review import build_review_queue
from cad2gis.settings import AppSettings


class Stage(str, Enum):
    INGEST = "ingest"
    NORMALIZE = "normalize"
    MAP = "map"
    RESOLVE = "resolve"
    VALIDATE = "validate"
    WRITE = "write"


ProgressCallback = Callable[[Stage, str], None]


@dataclass
class CAD2GISPipeline:
    settings: AppSettings

    def run(
        self,
        input_file: Path,
        output_dir: Path | None = None,
        on_progress: ProgressCallback | None = None,
        conversion_record: ConversionRecord | None = None,
    ) -> PipelineResult:
        input_file = input_file.resolve()
        output_dir = (output_dir or self.settings.output_dir).resolve()
        profile = FTTHProfile.load(self.settings.profile_dir)

        _progress(on_progress, Stage.INGEST, "读取 DXF 并统计图元类型")
        reader = CADReader(self.settings)
        primitives = reader.read(input_file)
        _progress(on_progress, Stage.NORMALIZE, "执行保守预检与文字关联")
        normalizer = PreflightNormalizer(self.settings.preflight)
        normalized, preflight_findings = normalizer.run(primitives)
        associated = TextAssociator(self.settings.text_association).run(normalized)

        _progress(on_progress, Stage.MAP, "执行 FTTH 规则映射")
        mapper = FTTHMapper(profile)
        candidates = mapper.map_all(associated)
        if self.settings.llm.enabled:
            _progress(on_progress, Stage.RESOLVE, "解析未识别签名")
            resolver = OpenAICompatibleResolver(self.settings.llm, self.settings.profile_dir / "llm_output.schema.json")
            candidates = resolve_unresolved_candidates(candidates, resolver, profile, output_dir / "llm_signature_cache.json")
        features = mapper.to_features(candidates)
        _progress(on_progress, Stage.VALIDATE, "构建拓扑并执行质量校验")
        topology_findings = FTTHTopologyBuilder(self.settings.topology).enrich(features)
        findings = preflight_findings + topology_findings + FTTHValidator(profile, self.settings.topology).validate(features)
        review_queue = build_review_queue(candidates)

        _progress(on_progress, Stage.WRITE, "写出 GeoPackage 与审计报告")
        writer = ArtifactWriter(profile, self.settings)
        artifacts = writer.write(
            input_file=input_file,
            output_dir=output_dir,
            features=features,
            findings=findings,
            review_queue=review_queue,
            primitive_count=len(primitives),
            entity_counts=reader.entity_counts,
            unsupported_entity_counts=reader.unsupported_entity_counts,
            conversion_record=conversion_record,
        )
        return PipelineResult(
            input_file=str(input_file),
            output_gpkg=str(artifacts.gpkg_path) if artifacts.gpkg_path else None,
            report_json=str(artifacts.report_json_path),
            report_html=str(artifacts.report_html_path),
            features=features,
            review_queue=review_queue,
            findings=findings,
            counters=artifacts.counters,
            conversion_record=conversion_record,
        )


def _progress(callback: ProgressCallback | None, stage: Stage, message: str) -> None:
    if callback is not None:
        callback(stage, message)

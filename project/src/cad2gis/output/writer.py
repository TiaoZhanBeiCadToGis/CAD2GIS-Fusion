"""GeoPackage and human-readable conversion report writer."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import geopandas as gpd
from shapely.geometry import shape

from cad2gis.contracts import ConversionRecord, GISFeature, SemanticCandidate, ValidationFinding
from cad2gis.domain.ftth.profile import FTTHProfile
from cad2gis.settings import AppSettings
from cad2gis.utils import dump_json


@dataclass(frozen=True)
class OutputArtifacts:
    gpkg_path: Path | None
    report_json_path: Path
    report_html_path: Path
    counters: dict[str, int]


class ArtifactWriter:
    def __init__(self, profile: FTTHProfile, settings: AppSettings) -> None:
        self.profile = profile
        self.settings = settings

    def write(
        self,
        *,
        input_file: Path,
        output_dir: Path,
        features: list[GISFeature],
        findings: list[ValidationFinding],
        review_queue: list[SemanticCandidate],
        primitive_count: int,
        entity_counts: dict[str, int],
        unsupported_entity_counts: dict[str, int],
        conversion_record: ConversionRecord | None = None,
    ) -> OutputArtifacts:
        output_dir.mkdir(parents=True, exist_ok=True)
        stem = input_file.stem
        gpkg_path = output_dir / f"{stem}_ftth.gpkg"
        if gpkg_path.exists():
            gpkg_path.unlink()
        feature_counts: dict[str, int] = {}
        for layer in self.profile.layers:
            layer_features = [feature for feature in features if feature.target_layer == layer]
            feature_counts[layer] = len(layer_features)
            if layer_features:
                frame = self._frame(layer_features)
                frame.to_file(gpkg_path, layer=layer, driver="GPKG")
        if not any(feature_counts.values()):
            gpkg_path = None
        counters = {
            "cad_entities_total": sum(entity_counts.values()),
            "input_primitives": primitive_count,
            "unsupported_entities": sum(unsupported_entity_counts.values()),
            "mapped_features": len(features),
            "review_required": len(review_queue),
            "validation_errors": sum(item.severity == "error" for item in findings),
            "validation_warnings": sum(item.severity == "warning" for item in findings),
            **{f"layer_{layer}": count for layer, count in feature_counts.items()},
        }
        report = {
            "input_file": str(input_file),
            "profile": self.profile.name,
            "crs": self.settings.crs or self.profile.default_crs,
            "crs_status": "declared" if self.settings.crs or self.profile.default_crs else "unresolved",
            "outputs": {"gpkg": str(gpkg_path) if gpkg_path else None},
            "dwg_conversion": conversion_record.as_dict() if conversion_record else None,
            "entity_inventory": {
                "all": entity_counts,
                "unsupported": unsupported_entity_counts,
            },
            "counters": counters,
            "findings": findings,
            "review_queue": review_queue,
            "features": features,
        }
        json_path = output_dir / f"{stem}_report.json"
        html_path = output_dir / f"{stem}_report.html"
        dump_json(json_path, report)
        html_path.write_text(self._html(report), encoding="utf-8")
        return OutputArtifacts(gpkg_path, json_path, html_path, counters)

    def _frame(self, features: list[GISFeature]) -> gpd.GeoDataFrame:
        rows: list[dict[str, Any]] = []
        for feature in features:
            row = dict(feature.attributes)
            row.update(
                feature_id=feature.feature_id,
                confidence=feature.confidence.value,
                review_required=feature.review_required,
                source_handles=",".join(ref.handle for ref in feature.source_refs),
                evidence=" | ".join(f"{item.kind}:{item.rule_id or ''}" for item in feature.evidence),
                geometry=shape(feature.geometry),
            )
            rows.append(row)
        return gpd.GeoDataFrame(rows, geometry="geometry", crs=self.settings.crs or self.profile.default_crs)

    @staticmethod
    def _html(report: dict[str, Any]) -> str:
        counters = report["counters"]
        findings = report["findings"]
        inventory = report["entity_inventory"]
        rows = "".join(f"<li><code>{item.rule_id}</code> [{item.severity}] {item.message}</li>" for item in findings[:100])
        metrics = "".join(f"<tr><td>{name}</td><td>{value}</td></tr>" for name, value in counters.items())
        entity_rows = "".join(f"<tr><td>{name}</td><td>{value}</td></tr>" for name, value in inventory["all"].items())
        unsupported = ", ".join(f"{name}={value}" for name, value in inventory["unsupported"].items()) or "无"
        dwg = report.get("dwg_conversion")
        dwg_section = ""
        if dwg:
            warnings_text = "; ".join(dwg.get("warnings", [])) or "无"
            dwg_section = (
                f"<h2>DWG→DXF 转换</h2>"
                f"<p>转换器：{dwg['converter_name']}"
                f"（{dwg.get('converter_version') or '版本未知'}）</p>"
                f"<p>源文件 SHA-256：{dwg['source_sha256']}</p>"
                f"<p>转换后 SHA-256：{dwg.get('converted_sha256') or 'N/A'}</p>"
                f"<p>DXF 版本：{dwg['dxf_version']}</p>"
                f"<p>转换耗时：{dwg['duration_seconds']}s</p>"
                f"<p>警告：{warnings_text}</p>"
            )
        return f"""<!doctype html><html lang='zh-CN'><meta charset='utf-8'><title>CAD2GIS 转换报告</title>
<body><h1>CAD2GIS FTTH 转换报告</h1><p>输入：{report['input_file']}</p><p>CRS：{report['crs'] or '未解析'}</p>
{dwg_section}
<h2>统计</h2><table border='1'><tr><th>指标</th><th>数值</th></tr>{metrics}</table>
<h2>CAD 图元清单</h2><table border='1'><tr><th>类型</th><th>数量</th></tr>{entity_rows}</table><p>未支持：{unsupported}</p>
<h2>校验结果（前 100 条）</h2><ul>{rows or '<li>无问题</li>'}</ul></body></html>"""

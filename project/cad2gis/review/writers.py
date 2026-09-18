"""Consistent JSON, GeoPackage, HTML and manifest writers for a review run."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import html
import json
from pathlib import Path
from typing import Any

import geopandas as gpd
import pandas as pd
import pyogrio

from .metrics import calculate_review_metrics
from .models import ReviewDataset, ReviewFinding, ReviewRun


ARTIFACT_NAMES = (
    "review.json", "review.gpkg", "review.html", "review_metrics.json",
    "decisions.json",
)


def _json_text(value: object, *, pretty: bool = True) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True,
        indent=2 if pretty else None, separators=None if pretty else (",", ":"),
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _geometry_for_ref(dataset: ReviewDataset, reference: str):
    layer, separator, identity = reference.partition(":")
    if not separator:
        return None, None
    if layer == "CANDIDATE":
        for candidate_layer in ("candidate_objects", "candidate_relations"):
            frame = dataset.layers.get(candidate_layer)
            if frame is None or "candidate_id" not in frame.columns:
                continue
            matches = frame[frame["candidate_id"].astype(str) == identity]
            if not matches.empty and "geometry" in matches:
                return matches.geometry.iloc[0], matches.crs
        return None, None
    frame = dataset.layers.get(layer)
    if frame is None:
        return None, None
    for field in ("HANDLE", "CODE"):
        if field not in frame.columns:
            continue
        matches = frame[frame[field].astype(str) == identity]
        if not matches.empty and "geometry" in matches:
            return matches.geometry.iloc[0], frame.crs
    return None, None


def _finding_row(finding: ReviewFinding) -> dict[str, Any]:
    return {
        "finding_id": finding.finding_id,
        "rule_id": finding.rule_id,
        "status": finding.status.value,
        "severity": finding.severity.value,
        "category": finding.category,
        "layer": finding.layer or "",
        "summary": finding.summary,
        "feature_refs": _json_text(list(finding.feature_refs), pretty=False),
        "source_refs": _json_text(list(finding.source_references), pretty=False),
        "remediation": finding.remediation,
        "expected": _json_text(dict(finding.expected), pretty=False),
        "actual": _json_text(dict(finding.actual), pretty=False),
    }


def _geometry_bucket(geometry: object) -> str | None:
    geom_type = getattr(geometry, "geom_type", "")
    if "Point" in geom_type:
        return "review_point"
    if "Line" in geom_type:
        return "review_line"
    if "Polygon" in geom_type:
        return "review_polygon"
    return None


def write_review_gpkg(path: Path, run: ReviewRun, dataset: ReviewDataset) -> None:
    buckets: dict[str, list[dict[str, Any]]] = {
        "review_point": [], "review_line": [], "review_polygon": [],
        "review_table": [],
    }
    bucket_crs: dict[str, object] = {}
    default_crs = next(
        (frame.crs for frame in dataset.layers.values()
         if hasattr(frame, "crs") and frame.crs is not None),
        None,
    )
    for finding in run.findings:
        geometry = None
        crs = None
        for reference in finding.feature_refs:
            geometry, crs = _geometry_for_ref(dataset, reference)
            if geometry is not None and not geometry.is_empty:
                break
        bucket = _geometry_bucket(geometry)
        row = _finding_row(finding)
        if bucket is None:
            buckets["review_table"].append(row)
        else:
            row["geometry"] = geometry
            buckets[bucket].append(row)
            bucket_crs.setdefault(bucket, crs)

    columns = tuple(_finding_row(run.findings[0])) if run.findings else (
        "finding_id", "rule_id", "status", "severity", "category", "layer",
        "summary", "feature_refs", "source_refs", "remediation", "expected", "actual",
    )
    geometry_types = {
        "review_point": "Point",
        "review_line": "LineString",
        "review_polygon": "Polygon",
    }
    first = True
    for bucket in ("review_point", "review_line", "review_polygon"):
        rows = buckets[bucket]
        if rows:
            frame = gpd.GeoDataFrame(
                rows, geometry="geometry", crs=bucket_crs.get(bucket)
            )
        else:
            frame = gpd.GeoDataFrame(
                {column: pd.Series(dtype="str") for column in columns},
                geometry=gpd.GeoSeries([], dtype="geometry"),
                crs=bucket_crs.get(bucket, default_crs),
            )
        pyogrio.write_dataframe(
            frame, path, layer=bucket, driver="GPKG", append=not first,
            geometry_type=geometry_types[bucket],
        )
        first = False
    table = pd.DataFrame(buckets["review_table"])
    if table.empty:
        table = pd.DataFrame({column: pd.Series(dtype="str") for column in columns})
    pyogrio.write_dataframe(
        table, path, layer="review_table", driver="GPKG", append=not first,
    )


def write_review_html(path: Path, run: ReviewRun, metrics: dict[str, object]) -> None:
    evaluation_rows = "".join(
        "<tr>" + "".join(
            f"<td>{html.escape(str(value))}</td>"
            for value in (item.rule_id, item.title, item.status.value,
                          item.evaluated_object_count, item.applicable_object_count)
        ) + "</tr>"
        for item in run.evaluations
    )
    finding_rows = "".join(
        "<article><h3>" + html.escape(item.finding_id) + " · "
        + html.escape(item.rule_id) + "</h3><p>" + html.escape(item.summary)
        + "</p><p><strong>对象：</strong>" + html.escape(", ".join(item.feature_refs) or "任务级")
        + "</p><p><strong>整改：</strong>" + html.escape(item.remediation) + "</p></article>"
        for item in run.findings
    ) or "<p>本批次未产生问题记录。</p>"
    document = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>智能审查 {html.escape(run.review_run_id)}</title>
<style>body{{font:15px/1.6 system-ui;margin:2rem;max-width:1100px}}table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #ddd;padding:.45rem;text-align:left}}article{{border:1px solid #ddd;border-radius:8px;padding:0 1rem;margin:1rem 0}}</style></head>
<body><h1>通信基建智能审查报告</h1><p>运行：{html.escape(run.review_run_id)}；输入版本：{html.escape(run.input_version)}；规则版本：{html.escape(run.rule_version)}</p>
<p>规则执行覆盖率：{float(metrics['execution_coverage']):.1%}；问题可定位率：{float(metrics['locatable_rate']):.1%}。本报告不包含未经人工真值验证的准确率。</p>
<h2>规则执行</h2><table><thead><tr><th>规则</th><th>名称</th><th>状态</th><th>已核对象</th><th>适用对象</th></tr></thead><tbody>{evaluation_rows}</tbody></table>
<h2>问题与整改</h2>{finding_rows}</body></html>"""
    path.write_text(document, encoding="utf-8")


def write_review_artifacts(directory: Path, run: ReviewRun, dataset: ReviewDataset) -> None:
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "review.json").write_text(
        _json_text(run.to_record()), encoding="utf-8"
    )
    metrics = calculate_review_metrics(run)
    (directory / "review_metrics.json").write_text(
        _json_text(metrics), encoding="utf-8"
    )
    (directory / "decisions.json").write_text(
        _json_text({
            "schema_version": "1.0", "review_run_id": run.review_run_id,
            "revision": 0, "entries": [],
        }),
        encoding="utf-8",
    )
    write_review_gpkg(directory / "review.gpkg", run, dataset)
    write_review_html(directory / "review.html", run, metrics)
    files = {
        name: {"sha256": _sha256(directory / name), "size": (directory / name).stat().st_size}
        for name in ARTIFACT_NAMES if name != "decisions.json"
    }
    files["decisions.json"] = {
        "mutable_append_only": True,
        "size": (directory / "decisions.json").stat().st_size,
    }
    manifest = {
        "schema_version": "1.0",
        "review_run_id": run.review_run_id,
        "publication_status": "VALIDATED",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "input_version": run.input_version,
        "input_sha256": run.input_sha256,
        "rule_version": run.rule_version,
        "profile": run.profile,
        "target_type": run.target_type,
        "files": files,
    }
    (directory / "run_manifest.json").write_text(
        _json_text(manifest), encoding="utf-8"
    )


def verify_and_load_review(
    directory: Path, *, expected_run_id: str | None = None
) -> ReviewRun:
    manifest = json.loads((directory / "run_manifest.json").read_text(encoding="utf-8"))
    if manifest.get("publication_status") != "VALIDATED":
        raise ValueError("review run is not validated")
    for name, record in manifest.get("files", {}).items():
        path = directory / name
        expected_hash = record.get("sha256")
        if not path.is_file() or (
            expected_hash and _sha256(path) != str(expected_hash).upper()
        ):
            raise ValueError(f"review artifact hash mismatch: {name}")
    run = ReviewRun.from_record(
        json.loads((directory / "review.json").read_text(encoding="utf-8"))
    )
    if run.review_run_id != (expected_run_id or directory.name):
        raise ValueError("review run identity mismatch")
    return run

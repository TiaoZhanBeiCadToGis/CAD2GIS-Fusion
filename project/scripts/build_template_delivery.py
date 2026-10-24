# -*- coding: utf-8 -*-
"""Run CAD2GIS and produce one complete eight-layer QGIS delivery package.

The command is intentionally strict: success means ``Shape`` contains eight
Shapefile families, eight QML files, eight QMD files and one portable QGZ.
GeoPackage and audit reports remain beside (not inside) ``Shape``.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cad2gis.config import AppConfig
from cad2gis.conversion_manifest import (
    build_conversion_manifest,
    write_conversion_manifest,
)
from cad2gis.context import PipelineContext
from cad2gis.pipeline import run


LAYERS = ("SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO")


def _find_qgis_python(explicit: Path | None) -> Path:
    from cad2gis.runtime_paths import find_qgis_python
    return find_qgis_python(explicit)


def _validate_shape(shape_dir: Path, qgz: Path) -> None:
    missing = []
    for layer in LAYERS:
        for extension in (".shp", ".shx", ".dbf", ".prj", ".cpg", ".qml", ".qmd"):
            path = shape_dir / f"{layer}{extension}"
            if not path.is_file():
                missing.append(path.name)
    if not qgz.is_file():
        missing.append(qgz.name)
    if missing:
        raise RuntimeError("Incomplete template package: " + ", ".join(missing))


def _write_validated_manifest(
    context: PipelineContext,
    output: Path,
    gpkg: Path,
    qgz: Path,
    preview: Path,
) -> Path:
    """Publish a UI-neutral manifest only after package validation passes."""

    root = output.resolve()
    candidates = {
        "geopackage": gpkg,
        "qgis_project": qgz,
        "preview": preview,
    }
    for name, value in (
        ("audit_report_json", context.stats.get("report_json")),
        ("audit_report_html", context.stats.get("report_html")),
        ("review_workbench", context.stats.get("review_workbench")),
        ("review_manifest", context.stats.get("review_manifest")),
    ):
        if value and Path(value).is_file():
            candidates[name] = Path(value)
    artifacts = {
        name: path.resolve().relative_to(root)
        for name, path in candidates.items()
        if path.is_file()
    }
    payload = build_conversion_manifest(
        context,
        artifacts,
        conversion_run_id=output.name,
        publication_status="VALIDATED",
    )
    destination = write_conversion_manifest(
        output / "conversion_manifest.json", payload,
    )
    context.stats["conversion_manifest"] = str(destination)
    context.stats["publication_status"] = "VALIDATED"
    return destination


def main() -> int:
    # Windows terminals may inherit a legacy cp1252 code page even when paths
    # contain Chinese drawing names.  Delivery has already succeeded at this
    # point, so status printing must never turn that success into a false
    # command failure.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--project-name")
    parser.add_argument("--profile", choices=("auto", "morocco", "indonesia"), default="auto",
                        help="QGIS styling only; family rules and reviewed facts are resolved from CAD evidence")
    parser.add_argument("--semantic-profile", type=Path,
                        help="profile composition request; source evidence and SHA256 gates still apply")
    parser.add_argument("--basemap", choices=("auto", "on", "off"), default="auto")
    parser.add_argument("--target-epsg", type=int, help="Explicit delivery CRS; omit to use source evidence")
    parser.add_argument("--enable-llm", action="store_true",
                        help="request LLM review candidates after deterministic topology")
    parser.add_argument("--qgis-python", type=Path)
    args = parser.parse_args()

    input_path = args.input.resolve()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    project_root = PROJECT_ROOT
    config = AppConfig(config_dir=project_root / "config").load()
    # Keep template exports aligned with the local HTTP/QGIS application:
    # freeze a fresh review page against this run's final objects and sources.
    config._raw["review_workbench_enabled"] = True
    if args.semantic_profile:
        config.apply_semantic_profile(args.semantic_profile)
    if args.target_epsg is not None:
        config._raw["target_epsg"] = args.target_epsg
        config._raw["target_epsg_explicit"] = True
    started = time.perf_counter()

    def show_progress(message: str) -> None:
        elapsed = time.perf_counter() - started
        print(f"[{elapsed:7.1f}s] {message}", flush=True)

    show_progress(
        "开始 CAD 解析与语义流水线。大型 DWG 的转换、解析和空间分区可能需要数分钟。"
    )
    context = run(
        str(input_path),
        str(output),
        config,
        output_format="gpkg",
        enable_llm=args.enable_llm,
        on_progress=show_progress,
    )

    gpkg = output / "gpkg" / f"{input_path.stem}.gpkg"
    if not gpkg.is_file():
        matches = list((output / "gpkg").glob("*.gpkg"))
        if len(matches) != 1:
            raise RuntimeError(f"Cannot identify generated GeoPackage in {output / 'gpkg'}")
        gpkg = matches[0]

    shape_dir = output / "Shape"
    project_name = args.project_name or input_path.stem
    qgz = shape_dir / f"{project_name}.qgz"
    preview = output / f"{project_name}_preview.png"
    qgis_python = _find_qgis_python(args.qgis_python)
    qgis_profile = (
        args.profile
        if args.profile != "auto"
        else str(context.stats.get("drawing_profile") or "generic")
    )
    command = [
        str(qgis_python), str(project_root / "scripts" / "build_qgis_project.py"),
        str(gpkg), str(qgz), "--shape-dir", str(shape_dir),
        "--preview", str(preview), "--profile", qgis_profile,
        "--basemap", args.basemap,
    ]
    show_progress("业务数据已生成，开始构建 QGIS 工程、样式和预览图。")
    subprocess.run(subprocess.list2cmdline(command), cwd=project_root, check=True, shell=True)
    _validate_shape(shape_dir, qgz)
    manifest = _write_validated_manifest(context, output, gpkg, qgz, preview)
    show_progress("模板式交付包验证通过。")
    print(f"QGIS: {qgz}")
    print(f"Shape files: {len(list(shape_dir.iterdir()))}")
    print(f"GeoPackage: {gpkg}")
    print(f"Manifest: {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

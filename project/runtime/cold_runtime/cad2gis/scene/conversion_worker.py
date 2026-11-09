"""Private conversion child process. Never invoked with unregistered request paths."""

import json
import sys
from pathlib import Path

from .conversion_bridge import ConversionJob
from .conversion_projection import native_json, project_conversion, write_projection
from .service import SceneError


def run(root):
    job = ConversionJob.model_validate_json(
        (root / "job.json").read_text(encoding="utf-8")
    )
    if job.resource.kind in {"CSV", "XLSX"}:
        from .table_conversion import project_table

        snapshot = project_table(root, job)
        write_projection(snapshot, root / "engineering.gpkg")
        (root / "snapshot.json").write_text(
            json.dumps(snapshot.to_record(), ensure_ascii=False), encoding="utf-8"
        )
        return
    from cad2gis.config import AppConfig
    from cad2gis.pipeline import Pipeline

    config = AppConfig(str(root / "config")).load()
    config._raw.update(
        source_epsg=job.source_epsg,
        target_epsg=job.target_epsg,
        source_epsg_explicit=True,
        target_epsg_explicit=True,
        reviewed_drawing_autoload=False,
        profile_family_autoload=False,
        review_workbench_enabled=False,
        intermediate_dir=str(root / "intermediate"),
    )
    if job.resource.semantic_profile_ref is not None:
        from .conversion_artifacts import relative_file

        config.apply_semantic_profile(
            relative_file(root / "config", job.resource.semantic_profile_ref)
        )
    ctx = Pipeline(config, enable_llm=False).run(
        str(root / "input" / job.resource.path), str(root / "native"), "gpkg"
    )
    if (ctx.source_epsg, ctx.target_epsg) != (job.source_epsg, job.target_epsg):
        raise SceneError("CRS_REQUIRED", reason="CONVERSION_CRS_CHANGED")
    inventory = []
    for primitive in [*ctx.primitives, *ctx.annotations]:
        inventory.append(
            {
                "handle": primitive.handle,
                "entity_type": primitive.entity_type,
                "layer": primitive.layer,
                "declared_source_crs": job.source_epsg,
                "coordinate_space": "LOCAL_GRID"
                if (ctx.stats.get("crs_detection") or {})
                .get("embedded_geodata", {})
                .get("requires_local_grid_transform")
                else "DECLARED_SOURCE_CRS",
                "geometry_stage": "PARSED_PRIMITIVES_AFTER_PIPELINE",
                "text": primitive.text_content,
                "xdata": native_json(primitive.xdata),
                "block_attributes": native_json(primitive.block_attrs),
                "geometry_wkt": primitive.geometry.wkt
                if primitive.geometry is not None
                else None,
            }
        )
    (root / "source_inventory.json").write_text(
        json.dumps(inventory, ensure_ascii=False), encoding="utf-8"
    )
    snapshot = project_conversion(ctx, job)
    write_projection(snapshot, root / "engineering.gpkg")
    (root / "snapshot.json").write_text(
        json.dumps(snapshot.to_record(), ensure_ascii=False), encoding="utf-8"
    )


def main():
    root = Path(sys.argv[1]).resolve(strict=True)
    try:
        run(root)
        status, code = {"status": "SUCCEEDED"}, 0
    except SceneError as exc:
        status, code = (
            {"status": "FAILED", "reason": exc.details.get("reason", exc.code)},
            1,
        )
    except Exception as exc:  # noqa: BLE001 — process boundary returns safe failure; local log retains diagnostic
        import traceback

        traceback.print_exc()
        status, code = (
            {
                "status": "FAILED",
                "reason": "CONVERSION_WORKER_FAILED",
                "exception_type": type(exc).__name__,
            },
            1,
        )
    (root / "worker_status.json").write_text(json.dumps(status), encoding="utf-8")
    return code


if __name__ == "__main__":
    raise SystemExit(main())

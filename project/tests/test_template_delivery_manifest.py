from pathlib import Path

from cad2gis.context import PipelineContext
from scripts.build_template_delivery import _write_validated_manifest


def test_template_builder_writes_validated_relative_artifact_manifest(tmp_path: Path):
    source = tmp_path / "input.dxf"
    source.write_text("0\nEOF\n", encoding="ascii")
    output = tmp_path / "delivery"
    gpkg = output / "gpkg" / "delivery.gpkg"
    qgz = output / "Shape" / "delivery.qgz"
    preview = output / "delivery_preview.png"
    for path in (gpkg, qgz, preview):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"artifact")
    ctx = PipelineContext(input_path=str(source), output_path=str(output))
    ctx.stats["capabilities"] = {"merged": {}}
    ctx.stats["strategy_plan"] = {}
    review = output / "audit" / "review.html"
    review.parent.mkdir()
    review.write_text("review", encoding="utf-8")
    ctx.stats["review_workbench"] = str(review)

    manifest_path = _write_validated_manifest(ctx, output, gpkg, qgz, preview)

    payload = __import__("json").loads(manifest_path.read_text(encoding="utf-8"))
    assert payload["publication_status"] == "VALIDATED"
    assert payload["artifacts"] == {
        "geopackage": "gpkg/delivery.gpkg",
        "preview": "delivery_preview.png",
        "qgis_project": "Shape/delivery.qgz",
        "review_workbench": "audit/review.html",
    }

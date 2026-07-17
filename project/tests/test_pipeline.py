from pathlib import Path
import json

import ezdxf
import geopandas as gpd
import pyogrio

from cad2gis.pipeline import CAD2GISPipeline
from cad2gis.pipeline import Stage
from cad2gis.settings import AppSettings


def test_dxf_to_report_and_geopackage(tmp_path: Path) -> None:
    drawing = ezdxf.new("R2010")
    model = drawing.modelspace()
    model.add_point((0, 0), dxfattribs={"layer": "SITE"})
    model.add_text("PM-01", dxfattribs={"layer": "TEXT", "insert": (0, 0)})
    model.add_point((10, 0), dxfattribs={"layer": "BOITE"})
    model.add_text("PBO-001 16芯 PM-01", dxfattribs={"layer": "TEXT", "insert": (10, 0)})
    model.add_line((0, 0), (10, 0), dxfattribs={"layer": "CABLE"})
    model.add_text("CABLE-001 16F PM-01", dxfattribs={"layer": "TEXT", "insert": (5, 0)})
    input_file = tmp_path / "ftth.dxf"
    drawing.saveas(input_file)
    project_dir = Path(__file__).resolve().parents[1]
    settings = AppSettings.load(project_dir / "config" / "default_config.yaml", crs="EPSG:3857")
    stages: list[Stage] = []
    result = CAD2GISPipeline(settings).run(
        input_file,
        tmp_path / "out",
        on_progress=lambda stage, _message: stages.append(stage),
    )
    assert result.output_gpkg is not None
    assert Path(result.output_gpkg).exists()
    assert Path(result.report_json).exists()
    assert Path(result.report_html).exists()
    assert result.counters["mapped_features"] == 3
    assert result.counters["cad_entities_total"] == 6
    assert result.counters["unsupported_entities"] == 0
    assert stages == [Stage.INGEST, Stage.NORMALIZE, Stage.MAP, Stage.VALIDATE, Stage.WRITE]
    layers = set(pyogrio.list_layers(result.output_gpkg)[:, 0])
    assert layers == {"SITE", "BOITE", "CABLE"}
    cable = gpd.read_file(result.output_gpkg, layer="CABLE").iloc[0]
    assert cable["CODE"] == "CABLE-001"
    assert cable["ORIGINE"] == "PM-01"
    assert cable["EXTREMITE"] == "PBO-001"
    report = json.loads(Path(result.report_json).read_text(encoding="utf-8"))
    assert report["crs_status"] == "declared"
    assert report["counters"]["layer_CABLE"] == 1
    assert report["entity_inventory"]["all"] == {"LINE": 1, "POINT": 2, "TEXT": 3}

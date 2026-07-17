from pathlib import Path

import ezdxf

from cad2gis.ingest import CADReader
from cad2gis.settings import AppSettings

def test_curves_faces_and_unsupported_entities_are_audited(tmp_path: Path) -> None:
    drawing = ezdxf.new("R2010")
    model = drawing.modelspace()
    model.add_ellipse((0, 0), major_axis=(2, 0), ratio=0.5)
    model.add_solid([(0, 0), (1, 0), (0, 1)])
    model.add_ray((0, 0), (1, 0))
    input_file = tmp_path / "inventory.dxf"
    drawing.saveas(input_file)

    project_dir = Path(__file__).resolve().parents[1]
    settings = AppSettings.load(project_dir / "config" / "default_config.yaml", crs="EPSG:3857")
    reader = CADReader(settings)
    primitives = reader.read(input_file)

    assert [primitive.entity_type for primitive in primitives] == ["ELLIPSE", "SOLID"]
    assert primitives[0].geometry["type"] == "LineString"
    assert primitives[1].geometry["type"] == "Polygon"
    assert reader.entity_counts == {"ELLIPSE": 1, "RAY": 1, "SOLID": 1}
    assert reader.unsupported_entity_counts == {"RAY": 1}

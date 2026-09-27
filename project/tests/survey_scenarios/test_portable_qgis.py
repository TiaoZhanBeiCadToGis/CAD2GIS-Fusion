from __future__ import annotations

import zipfile
from pathlib import Path

import geopandas as gpd
import pytest

from cad2gis.survey_scenarios import ScenarioError
from scripts.freeze_design_input import BUSINESS_LAYERS


def _qgz(
    path: Path,
    datasource: str = "./SITE.shp",
    *,
    additional_datasource: str | None = None,
) -> Path:
    datasources = {
        layer: datasource if layer == "SITE" else f"./{layer}.shp"
        for layer in BUSINESS_LAYERS
    }
    qgs = (
        "<?xml version='1.0' encoding='UTF-8'?>"
        "<qgis projectname='Old project'><title>Old project</title>"
        "<projectlayers>"
        + "".join(
            f"<maplayer><id>{layer}</id><datasource>{source}</datasource></maplayer>"
            for layer, source in datasources.items()
        )
        + (
            ""
            if additional_datasource is None
            else (
                "<maplayer><id>CONTEXT</id>"
                f"<datasource>{additional_datasource}</datasource></maplayer>"
            )
        )
        + "</projectlayers></qgis>"
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("old_project.qgs", qgs)
        archive.writestr("old_project_styles.db", b"style-cache")
    return path


def test_template_geodataframes_write_complete_eight_layer_bundle(tmp_path, projected) -> None:
    from cad2gis.output_writer import write_template_geodataframes

    layers = {name: frame.copy(deep=True) for name, frame in projected.public_layers.items()}
    layers["IMB"]["TYPE_BATIMENT"] = "RESIDENTIEL"
    shape_dir = tmp_path / "Shape"

    written = write_template_geodataframes(layers, shape_dir)

    assert set(written) == {
        shape_dir / f"{layer}{suffix}"
        for layer in BUSINESS_LAYERS
        for suffix in (".shp", ".shx", ".dbf", ".prj", ".cpg")
    }
    for layer in BUSINESS_LAYERS:
        loaded = gpd.read_file(shape_dir / f"{layer}.shp")
        assert len(loaded) == len(projected.public_layers[layer])
        assert loaded.crs.to_string().upper() == "EPSG:4326"
    assert "TYPE_BATIM" in gpd.read_file(shape_dir / "IMB.shp").columns


def test_portable_qgz_rewrites_title_and_keeps_relative_datasource(tmp_path) -> None:
    from cad2gis.survey_scenarios.portable_qgis import write_portable_qgz

    destination = tmp_path / "scenario.qgz"
    write_portable_qgz(_qgz(tmp_path / "template.qgz"), destination, "Scenario title")

    with zipfile.ZipFile(destination) as archive:
        assert "scenario.qgs" in archive.namelist()
        payload = archive.read("scenario.qgs").decode("utf-8")
    assert "Scenario title" in payload
    assert "./SITE.shp" in payload
    assert "C:/" not in payload
    assert "D:/" not in payload


@pytest.mark.parametrize(
    "datasource",
    ["C:/private/SITE.shp", "D:\\private\\SITE.shp", "/private/SITE.shp", "../SITE.shp"],
)
def test_portable_qgz_rejects_unsafe_business_datasource(tmp_path, datasource) -> None:
    from cad2gis.survey_scenarios.portable_qgis import write_portable_qgz

    with pytest.raises(ScenarioError) as exc_info:
        write_portable_qgz(
            _qgz(tmp_path / "unsafe.qgz", datasource),
            tmp_path / "out.qgz",
            "Unsafe",
        )
    assert exc_info.value.code == "QGIS_TEMPLATE_UNSAFE"


def test_portable_qgz_rejects_absolute_non_business_datasource(tmp_path) -> None:
    from cad2gis.survey_scenarios.portable_qgis import write_portable_qgz

    template = _qgz(
        tmp_path / "unsafe-context.qgz",
        additional_datasource="/private/context.tif",
    )

    with pytest.raises(ScenarioError) as exc_info:
        write_portable_qgz(template, tmp_path / "out.qgz", "Unsafe context")

    assert exc_info.value.code == "QGIS_TEMPLATE_UNSAFE"

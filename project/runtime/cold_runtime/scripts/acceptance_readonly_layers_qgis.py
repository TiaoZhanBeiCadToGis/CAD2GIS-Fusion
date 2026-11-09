"""Native QGIS smoke: browse a writable copy without changing source bytes.

Run using the supported QGIS Python launcher. Inputs are never edited. The
output directory must not exist; all rendering/project work uses its own copy.
"""

import argparse
import gc
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import sys
from contextlib import closing
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inspect(path):
    with closing(
        sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as db:
        names = [
            x[0]
            for x in db.execute(
                "SELECT table_name FROM gpkg_contents WHERE data_type='features'"
            )
        ]
        result = {}
        for name in names:
            quoted = '"' + name.replace('"', '""') + '"'
            result[name] = db.execute("SELECT count(*) FROM " + quoted).fetchone()[0]
        return result


def run(source, output):
    from qgis.core import (
        Qgis,
        QgsApplication,
        QgsExpression,
        QgsMapRendererSequentialJob,
        QgsMapSettings,
        QgsProject,
    )
    from qgis.PyQt.QtCore import QSize

    from qgis_plugin.cad2gis_design.readonly_layers import open_readonly_vector_layer

    if output.exists() or output.is_symlink():
        raise ValueError("output directory must be new")
    if source.is_symlink() or not source.is_file():
        raise ValueError("registered static input required")
    if any(
        Path(str(source) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")
    ):
        raise ValueError("input has active SQLite companions")
    original = sha(source)
    work = output / "view"
    work.mkdir(parents=True)
    path = work / "preview.gpkg"
    shutil.copyfile(source, path)
    # Physical write access stays enabled: provider opening must enforce RO.
    path.chmod(stat.S_IREAD | stat.S_IWRITE)
    expected = inspect(path)
    assert expected and any(expected.values())
    app = QgsApplication([], False)
    app.initQgis()
    project, layers = QgsProject.instance(), []
    job = settings = layer = None
    try:
        for name, count in expected.items():
            layer = open_readonly_vector_layer(str(path) + "|layername=" + name, name)
            assert layer.isValid(), name
            assert layer.featureCount() == count, name
            assert len(list(layer.getFeatures())) == count, name
            assert layer.startEditing() is False, name
            if "option_key" in [x.name() for x in layer.fields()]:
                first = next(layer.getFeatures(), None)
                if first is not None:
                    layer.setSubsetString(
                        '"option_key"=' + QgsExpression.quotedValue(first["option_key"])
                    )
                    layer.updateExtents()
            layers.append(layer)
        project.addMapLayers(layers)
        settings = QgsMapSettings()
        settings.setDestinationCrs(layers[0].crs())
        settings.setLayers(layers)
        settings.setOutputSize(QSize(640, 480))
        extent = layers[0].extent()
        for layer in layers[1:]:
            extent.combineExtentWith(layer.extent())
        settings.setExtent(extent)
        job = QgsMapRendererSequentialJob(settings)
        job.start()
        job.waitForFinished()
        rendered = job.renderedImage()
        assert not rendered.isNull() and rendered.save(str(output / "preview.png"))
        assert sha(path) == original
        project.setFilePathStorage(Qgis.FilePathType.Relative)
        project.setFileName(str(work / "readonly.qgz"))
        assert project.write()
        visible_counts = {layer.name(): layer.featureCount() for layer in layers}
        job = settings = layer = None
        project.clear()
        layers.clear()
        gc.collect()
        moved = output / "moved_view"
        assert work.resolve().parent == output.resolve() and not moved.exists()
        # Provider pools can retain file handles until QGIS exits on Windows.
        # Resolve every layer against a relocated copy to prove portability.
        shutil.copytree(work, moved)
        path = moved / "preview.gpkg"
        assert project.read(str(moved / "readonly.qgz"))
        for layer in project.mapLayers().values():
            assert Path(layer.source().split("|")[0]).resolve() == path.resolve()
            assert (
                layer.isValid() and layer.featureCount() == visible_counts[layer.name()]
            )
            assert layer.startEditing() is False
        assert len(project.mapLayers()) == len(expected)
        layer = None
        project.clear()
        gc.collect()
        assert sha(path) == original and inspect(path) == expected
        assert sha(source) == original
        report = {
            "status": "PASS",
            "qgis_version": Qgis.QGIS_VERSION,
            "source_sha256": original,
            "source_unchanged": True,
            "writable_copy_bytes_unchanged": True,
            "layers": expected,
            "filter_render_save_relocate_reopen": True,
        }
        (output / "report.json").write_text(
            json.dumps(report, indent=2), encoding="utf-8"
        )
        return report
    finally:
        job = settings = layer = None
        project.clear()
        layers.clear()
        gc.collect()
        app.exitQgis()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--gpkg", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.gpkg.resolve(), args.output.absolute())), flush=True)

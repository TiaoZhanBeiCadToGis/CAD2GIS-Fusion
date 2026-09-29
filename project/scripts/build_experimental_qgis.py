"""Build and reopen a standalone experimental QGZ from copied, local files.

Run with a PyQGIS-capable interpreter. Both GeoPackages must already reside in
the target draft directory; this script never writes the original conversion.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path


FACT_LAYERS = (
    "SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO",
)


def build(directory: Path, source_gpkg: Path) -> Path:
    from qgis.core import Qgis, QgsApplication, QgsProject, QgsVectorLayer

    directory = directory.resolve(strict=True)
    source_gpkg = source_gpkg.resolve(strict=True)
    if source_gpkg.parent != directory or source_gpkg.name != "source_facts.gpkg":
        raise ValueError("source must be the draft-local, hashed copy")
    proposal_gpkg = (directory / "proposals.gpkg").resolve(strict=True)
    if proposal_gpkg.parent != directory:
        raise ValueError("proposal must be draft-local")

    app = QgsApplication([], False)
    app.initQgis()
    project = QgsProject.instance()
    try:
        tree = project.layerTreeRoot()
        facts = tree.addGroup("Existing converted assets (unchanged)")
        proposals = tree.insertGroup(0, "Experimental design proposals — NOT ENGINEERING APPROVED")
        for name in FACT_LAYERS:
            layer = QgsVectorLayer(f"{source_gpkg.as_posix()}|layername={name}", name, "ogr")
            if not layer.isValid():
                raise ValueError(f"invalid source layer: {name}")
            project.addMapLayer(layer, False)
            facts.addLayer(layer)
        line = QgsVectorLayer(
            f"{proposal_gpkg.as_posix()}|layername=DESIGN_PROPOSAL",
            "Experimental candidate lines", "ogr",
        )
        if not line.isValid():
            raise ValueError("invalid DESIGN_PROPOSAL layer")
        project.addMapLayer(line, False)
        proposals.addLayer(line)
        if line.crs().isValid():
            project.setCrs(line.crs())
        path = directory / "proposal.qgz"
        project.setFileName(str(path))
        project.setFilePathStorage(Qgis.FilePathType.Relative)
        if not project.write():
            raise ValueError("QGIS could not write project")
        project.clear()
        if not project.read(str(path)):
            raise ValueError("QGIS could not reopen project")
        if len(project.mapLayers()) != len(FACT_LAYERS) + 1:
            raise ValueError("QGIS reopen lost layers")
        if any(not layer.isValid() for layer in project.mapLayers().values()):
            raise ValueError("QGIS reopen has invalid layers")
        return path
    finally:
        project.clear()
        app.exitQgis()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("source_gpkg", type=Path)
    args = parser.parse_args()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    print(build(args.directory, args.source_gpkg))


if __name__ == "__main__":
    main()

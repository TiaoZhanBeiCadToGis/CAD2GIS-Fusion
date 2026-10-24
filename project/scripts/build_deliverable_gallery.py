"""Build portable gallery copies and real QGIS renders; run with python-qgis-ltr.

Original projects and data are only read. --verify reopens ZIPs after relocation
in a fresh QGIS process and checks every vector provider and feature count.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qgis.core import (Qgis, QgsApplication, QgsCoordinateTransform, QgsMapRendererParallelJob,
                       QgsMapSettings, QgsProject, QgsRectangle, QgsReferencedRectangle, QgsVectorLayer)
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor, QFontDatabase

ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT / "project"
DATA = PROJECT / "data/gallery"
MEDIA = ROOT / "web/public/media/gallery"
CONFIG = PROJECT / "config/deliverable_gallery.json"
SIDECARS = {".shp", ".shx", ".dbf", ".prj", ".cpg", ".qml", ".qmd", ".qix", ".sbn", ".sbx"}


def entry(identifier, title, subtitle, region, category, status, description, source,
          provenance, caveats=(), extras=()):
    return dict(id=identifier, title=title, subtitle=subtitle, region=region,
                category=category, status=status, description=description,
                source_project=source, provenance=provenance, caveats=list(caveats), extras=list(extras))


SOURCES = [
    entry("morocco-aga-conversion", "Al Baraka TR2", "Agadir standardized network", "Morocco", "Conversion", "Converted",
          "The eight-layer FiberWeave delivery for Al Baraka, with network assets, cable routes and service areas.",
          "data/output/final/Morocco/Shape/AGA_Morocco.qgz", "FiberWeave conversion: AGA-Al Baraka TR2",
          (), ("data/output/final/Morocco/gpkg", "data/output/final/Morocco/conversion_manifest.json",
               "data/output/final/Morocco/field_fill_report.json")),
    entry("morocco-hca02", "HCA02 / SRO 94", "Supplied engineering reference", "Morocco", "Reference source", "Reference",
          "The supplied SRO 94 project, retaining the original engineering symbology and attribute tables.",
          "data/reference/golden/HCA02/Shape/SRO94.qgz", "Supplied Morocco reference: HCA02 / SRO94.qgz",
          ("IMB is a non-spatial attribute table in this source project.",)),
    entry("morocco-hca03", "HCA03 / SRO 95", "Supplied engineering reference", "Morocco", "Reference source", "Reference",
          "The SRO 95 reference drawing with its original distribution network, structures and coverage boundaries.",
          "data/reference/golden/HCA03/Shape/SRO 95.qgz", "Supplied Morocco reference: HCA03 / SRO 95.qgz"),
    entry("morocco-eja02-mrj02", "EJA02–MRJ02", "Supplied engineering reference", "Morocco", "Reference source", "Reference",
          "A distinct two-area Morocco reference project, preserved with the supplied layer structure and styles.",
          "data/reference/golden/EJA02-MRJ02/Shape/EJA02-MRJ02.qgz", "Supplied Morocco reference: EJA02-MRJ02.qgz",
          ("Original IMB and PTECH provider counts differ from readable records. Gallery totals count actual readable features; source files are preserved.",)),
    entry("morocco-jad-marjane", "JAD–Marjane", "Plan de récolement as-built reference", "Morocco", "Reference source", "Reference",
          "The supplied as-built reference project for JAD–Marjane, including the network's original feature attributes.",
          "data/reference/golden/Plan_de_récolement/Shape/SHP JAD-MARJANE.qgz", "Supplied Morocco reference: Plan de récolement / SHP JAD-MARJANE.qgz",
          ("The source reports one more feature than is readable; gallery totals use readable records.",)),
    entry("morocco-aga-engineering", "Al Baraka Engineering", "Editable network workspace", "Morocco", "Engineering draft", "Draft",
          "An editable engineering workspace with source and working layers, plus the saved quantity-analysis layers.",
          "data/output/engineering/AGA-20261018/工程编辑.qgz", "FiberWeave engineering workspace: AGA-20261018",
          ("Draft workspace; source and working layers overlap and feature totals include both.",),
          ("data/output/engineering/AGA-20261018/workspace.json",)),
    entry("morocco-aga-review-r01", "Al Baraka Review R01", "Engineering review package", "Morocco", "Review", "Review required",
          "The saved R01 review drawing, with its GeoPackage, findings, quantities and printable engineering sheet.",
          "data/output/engineering/AGA-20261018/Review-R01-20261018/Review.qgz", "FiberWeave review: AGA R01, 18 Oct 2026",
          ("DRAFT_REVIEW_ONLY. Approval has not been assessed.",),
          ("data/output/engineering/AGA-20261018/Review-R01-20261018",)),
    entry("indonesia-gorontalo-conversion", "Hutabohu, Gorontalo", "Standardized network delivery", "Indonesia", "Conversion", "Converted",
          "The eight-layer delivery for Dusun Menara and Pusat Hutabohu, retaining homes, equipment and cable routes.",
          "data/output/final/Indonesia/Shape/Gorontalo_Indonesia.qgz", "FiberWeave conversion: APD Dusun Menara dan Pusat Hutabohu Gorontalo",
          (), ("data/output/final/Indonesia/gpkg", "data/output/final/Indonesia/conversion_manifest.json",
               "data/output/final/Indonesia/field_fill_report.json")),
    entry("indonesia-service-candidates", "Hutabohu Service Candidates", "Candidate home-to-FAT assignments", "Indonesia", "Design scenario", "Review required",
          "Candidate service relationships displayed alongside the formal network for engineering review.",
          "data/output/agent-review-20261021-final/Indonesia-candidate-review.qgz", "FiberWeave candidate review: 21 Oct 2026",
          ("Candidate assignments are not approved construction routes.",),
          ("data/output/agent-review-20261021-final/review-evidence.json", "data/output/agent-review-20261021-final/connectivity-tolerance.json")),
    entry("indonesia-road-review", "Hutabohu Road Review", "Source evidence and route sensitivity", "Indonesia", "Review", "Review required",
          "The saved road-based review with source boundaries, candidate paths, access-data gaps and inspection bookmarks.",
          "data/output/indonesia-real-acceptance-20261021/review/Indonesia-real-roads-review.qgz", "FiberWeave road review: independently reopened 21 Oct 2026",
          ("479 paths within the 25 m access assumption; 192 additional paths are sensitivity cases. 203 homes need access data.",
           "Candidate paths and model suggestions are not approved construction designs."),
          ("data/output/indonesia-real-acceptance-20261021/review/review-project-evidence.json",
           "data/output/indonesia-real-acceptance-20261021/review/native-reopen-evidence.json")),
]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def copy_data(source: Path, target: Path):
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.suffix.lower() == ".gpkg":
        with sqlite3.connect(source.as_uri() + "?mode=ro", uri=True) as src:
            with sqlite3.connect(target) as dst:
                src.backup(dst)
                assert dst.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    else:
        shutil.copy2(source, target)


def portable_copy(item):
    source = PROJECT / item["source_project"]
    folder = DATA / item["id"]
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "project.qgz"
    original_hash = sha(source)
    with zipfile.ZipFile(source) as archive:
        qgs_name = next(n for n in archive.namelist() if n.endswith(".qgs"))
        xml = ET.fromstring(archive.read(qgs_name))
        replacements = {}
        dependencies = []
        copied = set()
        for layer in xml.findall("./projectlayers/maplayer"):
            provider = layer.findtext("provider")
            raw = layer.findtext("datasource") or ""
            if provider == "wms":
                continue
            if provider != "ogr":
                raise ValueError(f"Unpackaged provider {provider}: {source}")
            filename, delimiter, suffix = raw.partition("|")
            dependency = (source.parent / filename).resolve()
            if not dependency.is_file():
                raise FileNotFoundError(f"Missing original dependency: {dependency}")
            group = hashlib.sha256(str(dependency.parent).encode()).hexdigest()[:10]
            data_folder = folder / "data" / group
            members = ([p for p in dependency.parent.glob(dependency.stem + ".*")
                        if p.suffix.lower() in SIDECARS] if dependency.suffix.lower() in SIDECARS else [dependency])
            for member in members:
                dest = data_folder / member.name
                if dest not in copied:
                    before = sha(member)
                    copy_data(member, dest)
                    assert sha(member) == before, f"Original changed while copying: {member}"
                    dependencies.append({"path": dest.relative_to(folder).as_posix(), "source_sha256": before,
                                         "sha256": sha(dest)})
                    copied.add(dest)
            # The editing workbench locates metadata beside the real GeoPackage.
            # Preserve identities and history fingerprints, but not machine-local links.
            workspace = dependency.parent / "workspace.json"
            if dependency.suffix.lower() == ".gpkg" and workspace.is_file():
                metadata = json.loads(workspace.read_text("utf-8"))
                report_ref = metadata.get("source_report", "")
                report_path = Path(report_ref)
                if not report_path.is_absolute():
                    report_path = dependency.parent / report_path
                if report_ref and report_path.is_file():
                    copy_data(report_path, data_folder / "source-review.json")
                    metadata["source_report"] = "source-review.json"
                else:
                    metadata["source_report"] = ""
                for key in ("source_project", "parent_project", "scenario_root"):
                    if key in metadata:
                        metadata["gallery_original_" + key + "_name"] = Path(metadata.pop(key)).name
                (data_folder / "workspace.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), "utf-8")
            relative = "./" + (data_folder / dependency.name).relative_to(folder).as_posix()
            replacements[raw] = relative + (delimiter + suffix if delimiter else "")
            layer.find("datasource").text = replacements[raw]
        for node in xml.iter():
            for key, value in list(node.attrib.items()):
                if value in replacements:
                    node.set(key, replacements[value])
        home = xml.find("homePath")
        if home is not None:
            home.set("path", ".")
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as output:
            for name in archive.namelist():
                if name.endswith(".qgs"):
                    output.writestr("project.qgs", ET.tostring(xml, encoding="utf-8", xml_declaration=True))
                else:
                    output.writestr(name, archive.read(name))
    for extra in item["extras"]:
        path = PROJECT / extra
        if not path.exists():
            continue
        files = path.rglob("*") if path.is_dir() else [path]
        for file in files:
            if not file.is_file() or file.suffix.lower() in {".qgz", ".qgs", ".qgd", ".gpkg", ".qpt"}:
                continue
            relative = file.relative_to(path) if path.is_dir() else Path(file.name)
            copy_data(file, folder / "evidence" / path.stem / relative)
    # Full GeoPackage exports are useful alongside Shapefile-backed projects.
    for extra in item["extras"]:
        path = PROJECT / extra
        if path.name == "gpkg" and path.is_dir():
            for file in path.glob("*.gpkg"):
                copy_data(file, folder / "exports" / file.name)
    assert sha(source) == original_hash
    return target, dependencies, original_hash


def normalize_saved_paths(path):
    """QGIS may reinsert absolute layout/GPS paths while writing relative projects."""
    with zipfile.ZipFile(path) as archive:
        contents = {name: archive.read(name) for name in archive.namelist()}
    qgs_name = next(name for name in contents if name.endswith(".qgs"))
    xml = ET.fromstring(contents[qgs_name])
    for node in xml.iter():
        if node.tag == "Option" and node.get("name") == "fiberweave/workspace":
            # On reopen, read_working_delivery refreshes this from the provider path.
            node.set("value", "")
        for key, value in list(node.attrib.items()):
            raw, delimiter, suffix = value.partition("|")
            candidate = Path(raw)
            if candidate.is_absolute() and candidate.resolve().is_relative_to(path.parent.resolve()):
                relative = "./" + candidate.resolve().relative_to(path.parent.resolve()).as_posix()
                node.set(key, relative + (delimiter + suffix if delimiter else ""))
    properties = xml.find("./properties/FiberWeave")
    if properties is not None:
        last_analysis = properties.find("last_analysis")
        if last_analysis is not None:
            properties.remove(last_analysis)
    contents[qgs_name] = ET.tostring(xml, encoding="utf-8", xml_declaration=True)
    temporary = path.with_suffix(".portable")
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in contents.items():
            archive.writestr(name, content)
    temporary.replace(path)


def inspect(project):
    layers = []
    for layer in project.mapLayers().values():
        vector = isinstance(layer, QgsVectorLayer)
        count = layer.featureCount() if vector else None
        assert layer.isValid(), f"Invalid layer: {layer.name()} {layer.source()}"
        assert not vector or count >= 0, f"Unreadable provider: {layer.name()}"
        # Force provider iteration, not merely cached featureCount metadata.
        if vector:
            actual = sum(1 for _ in layer.getFeatures())
            assert actual >= 0
        layers.append({"name": layer.name(), "provider": layer.providerType(),
                       "feature_count": actual if vector else None,
                       "provider_feature_count": count, "spatial": layer.isSpatial()})
    return layers


def render(project, path):
    layers = [layer for layer in project.layerTreeRoot().layerOrder()
              if isinstance(layer, QgsVectorLayer) and layer.isSpatial()
              and project.layerTreeRoot().findLayer(layer.id()).isVisible()]
    if not layers:
        layers = [l for l in project.mapLayers().values() if isinstance(l, QgsVectorLayer) and l.isSpatial()]
    bounds = QgsRectangle()
    bounds.setNull()
    for layer in layers:
        if layer.featureCount() <= 0:
            continue
        # Some supplied Shapefiles have stale stored extents; use readable geometry.
        actual_extent = QgsRectangle()
        actual_extent.setNull()
        for feature in layer.getFeatures():
            if feature.hasGeometry():
                actual_extent.combineExtentWith(feature.geometry().boundingBox())
        extent = QgsCoordinateTransform(layer.crs(), project.crs(), project).transformBoundingBox(actual_extent)
        bounds.combineExtentWith(extent)
    assert not bounds.isEmpty(), path
    bounds.scale(1.28)
    settings = QgsMapSettings()
    settings.setLayers(layers)
    settings.setDestinationCrs(project.crs())
    settings.setTransformContext(project.transformContext())
    settings.setExtent(bounds)
    settings.setOutputSize(QSize(1600, 1066))
    settings.setOutputDpi(130)
    settings.setBackgroundColor(QColor("#f5f6f3"))
    job = QgsMapRendererParallelJob(settings)
    job.start()
    job.waitForFinished()
    assert job.renderedImage().save(str(path))
    project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(bounds, project.crs()))


def build():
    MEDIA.mkdir(parents=True, exist_ok=True)
    items = []
    reports = []
    for source in SOURCES:
        item = dict(source)
        path, dependencies, source_hash = portable_copy(item)
        project = QgsProject()
        assert project.read(str(path)), path
        layers = inspect(project)
        # Keep optional web basemaps in the project, disabled for reliable offline opening.
        for layer in project.mapLayers().values():
            if layer.providerType() == "wms":
                project.layerTreeRoot().findLayer(layer.id()).setItemVisibilityChecked(False)
        project.setPresetHomePath(".")
        project.setFilePathStorage(Qgis.FilePathType.Relative)
        render(project, MEDIA / f"{item['id']}.png")
        assert project.write(str(path))
        vector_layers = [layer for layer in layers if layer["feature_count"] is not None]
        item.update(project_path=path.relative_to(PROJECT).as_posix(), validated=True,
                    layer_count=len(vector_layers), feature_count=sum(l["feature_count"] for l in vector_layers),
                    crs=project.crs().authid(), online_basemap_count=len(layers)-len(vector_layers),
                    preview_url=f"/media/gallery/{item['id']}.png", download_url=f"/media/gallery/{item['id']}.zip",
                    open_url=f"/api/gallery/{item['id']}/open", available=True, download_available=True)
        project.clear()
        normalize_saved_paths(path)
        backup = path.with_name(path.name + "~")
        if backup.is_file():
            backup.unlink()
        package_manifest = {"schema_version": 1, "id": item["id"], "title": item["title"],
                            "provenance": item["provenance"], "source_project_sha256": source_hash,
                            "layers": layers, "dependencies": dependencies, "caveats": item["caveats"],
                            "offline_note": "All vector data is included. Optional online basemaps are disabled and require network access."}
        (path.parent / "manifest.json").write_text(json.dumps(package_manifest, ensure_ascii=False, indent=2), "utf-8")
        (path.parent / "README.txt").write_text(
            item["title"] + "\n\nExtract this entire folder, then open project.qgz with QGIS 3.44 or later.\n"
            + "Keep the data folder beside the project. All referenced vector data and styles are included.\n"
            + "Optional online basemaps are disabled; enable them in QGIS when connected.\n\n"
            + item["provenance"] + "\n" + "\n".join(item["caveats"]) + "\n", "utf-8")
        archive = MEDIA / f"{item['id']}.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as package:
            for file in sorted(path.parent.rglob("*")):
                if file.is_file() and file.suffix not in {".qgz~", ".qgs~"} and not file.name.endswith("~"):
                    package.write(file, item["id"] + "/" + file.relative_to(path.parent).as_posix())
        item.update(package_bytes=archive.stat().st_size, package_sha256=sha(archive))
        reports.append({"id": item["id"], "layers": layers, "source_sha256": source_hash})
        items.append(item)
        print(f"BUILT {item['id']} {item['layer_count']} vector layers {item['feature_count']} features {item['package_bytes']} bytes", flush=True)
    document = {"schema_version": 1, "generated_at": datetime.now(timezone.utc).isoformat(), "items": items,
                "desktop": {"available": False, "reason": "Use the local FiberWeave website to launch QGIS."}}
    CONFIG.write_text(json.dumps(document, ensure_ascii=False, indent=2), "utf-8")
    public = {**document, "items": [{k: v for k, v in item.items() if k not in {"project_path", "source_project", "extras"}} for item in items]}
    (MEDIA / "catalog.json").write_text(json.dumps(public, ensure_ascii=False, indent=2), "utf-8")
    (DATA / "build-evidence.json").write_text(json.dumps(reports, ensure_ascii=False, indent=2), "utf-8")


def verify():
    document = json.loads(CONFIG.read_text("utf-8"))
    results = []
    with tempfile.TemporaryDirectory(prefix="fiberweave-gallery-relocated-") as temporary:
        for item in document["items"]:
            archive = MEDIA / f"{item['id']}.zip"
            assert sha(archive) == item["package_sha256"]
            with zipfile.ZipFile(archive) as package:
                assert package.testzip() is None
                package.extractall(temporary)
            root = Path(temporary) / item["id"]
            project = QgsProject()
            assert project.read(str(root / "project.qgz"))
            layers = inspect(project)
            assert sum(x["feature_count"] or 0 for x in layers) == item["feature_count"]
            for layer in project.mapLayers().values():
                if layer.providerType() == "ogr":
                    dependency = Path(layer.source().split("|", 1)[0]).resolve()
                    assert dependency.is_relative_to(root.resolve()), dependency
                    if layer.customProperty("fiberweave/edit_role", ""):
                        metadata = json.loads((dependency.parent / "workspace.json").read_text("utf-8"))
                        assert metadata["version"] == 1 and metadata["workspace_id"]
                        assert "source_project" not in metadata and "parent_project" not in metadata
            # Check nested layout and GPS fields too, not only provider datasources.
            with zipfile.ZipFile(root / "project.qgz") as saved:
                xml = ET.fromstring(saved.read(next(n for n in saved.namelist() if n.endswith(".qgs"))))
            for node in xml.iter():
                for value in list(node.attrib.values()) + [node.text or ""]:
                    assert not value.startswith(("D:/", "D:\\", "C:/", "C:\\")), value
            working_count = None
            if any(layer.customProperty("fiberweave/edit_role", "") for layer in project.mapLayers().values()):
                sys.path[:0] = [str(PROJECT), str(PROJECT / "qgis_plugin")]
                from cad2gis_design.workbench.editing import read_working_delivery
                working = read_working_delivery(project)
                assert working and working["working"] and working["map_allowed"]
                assert Path(working["workspace"]).is_relative_to(root)
                working_count = len(working["records"])
                assert working_count == 125
                del working
            project.clear()
            results.append({"id": item["id"], "valid": True, "layers": len(layers), "feature_count": item["feature_count"],
                            "working_records": working_count})
            print("REOPENED " + item["id"], flush=True)
        # Release GDAL's process-wide pool before Windows removes the relocation tree.
        QgsApplication.exitQgis()
    (DATA / "reopen-evidence.json").write_text(json.dumps({"qgis_version": Qgis.QGIS_VERSION,
        "fresh_process": True, "relocated_zip_reopen": True, "projects": results}, indent=2), "utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    app = QgsApplication([], False)
    app.initQgis()
    for name in ("arial.ttf", "msyh.ttc", "times.ttf"):
        font = Path("C:/Windows/Fonts") / name
        if font.is_file():
            QFontDatabase.addApplicationFont(str(font))
    verify() if args.verify else build()

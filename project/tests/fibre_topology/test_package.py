import json
import sqlite3

import pytest

from cad2gis.fibre_topology.assembler import assemble_topology
from cad2gis.fibre_topology.quality import validate_topology
from cad2gis.fibre_topology.sources import parse_source_bundle


def test_package_roundtrip_writes_attribute_tables_and_manifest(source_paths, tmp_path):
    from cad2gis.fibre_topology.package import load_topology_package, write_topology_package

    dataset = assemble_topology(parse_source_bundle(source_paths), project_code="EJA01-MRJ01")
    destination = tmp_path / "topology"
    manifest = write_topology_package(
        dataset, destination, quality_issues=validate_topology(dataset)
    )
    loaded = load_topology_package(destination)

    assert loaded.dataset.to_record() == dataset.to_record()
    assert manifest["publication_status"] == "NOT_PUBLISHED"
    assert set(manifest["files"]) == {
        "fibre_topology.gpkg",
        "fibre_topology.json",
        "quality_report.json",
    }
    with sqlite3.connect(destination / "fibre_topology.gpkg") as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert {"ft_cable", "ft_fibre", "ft_splice", "ft_evidence"} <= tables


def test_package_rejects_hash_mismatch(source_paths, tmp_path):
    from cad2gis.fibre_topology.package import (
        TopologyPackageError,
        load_topology_package,
        write_topology_package,
    )

    dataset = assemble_topology(parse_source_bundle(source_paths), project_code="EJA01-MRJ01")
    destination = tmp_path / "topology"
    write_topology_package(dataset, destination)
    (destination / "fibre_topology.json").write_text("{}", encoding="utf-8")

    with pytest.raises(TopologyPackageError, match="HASH_MISMATCH"):
        load_topology_package(destination)


def test_package_rejects_existing_destination_and_unexpected_files(source_paths, tmp_path):
    from cad2gis.fibre_topology.package import (
        TopologyPackageError,
        load_topology_package,
        write_topology_package,
    )

    dataset = assemble_topology(parse_source_bundle(source_paths), project_code="EJA01-MRJ01")
    destination = tmp_path / "topology"
    write_topology_package(dataset, destination)
    with pytest.raises(TopologyPackageError, match="DESTINATION_EXISTS"):
        write_topology_package(dataset, destination)

    (destination / "unexpected.txt").write_text("not allowed", encoding="utf-8")
    with pytest.raises(TopologyPackageError, match="UNEXPECTED_FILE"):
        load_topology_package(destination)


def test_manifest_contains_no_absolute_source_paths(source_paths, tmp_path):
    from cad2gis.fibre_topology.package import write_topology_package

    dataset = assemble_topology(parse_source_bundle(source_paths), project_code="EJA01-MRJ01")
    destination = tmp_path / "topology"
    write_topology_package(dataset, destination)

    manifest_text = (destination / "manifest.json").read_text(encoding="utf-8")
    manifest = json.loads(manifest_text)
    assert source_paths.routes_optiques.as_posix() not in manifest_text
    assert manifest["source_digest"] == dataset.source_digest

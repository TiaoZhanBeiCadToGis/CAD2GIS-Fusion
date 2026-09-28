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
    assert {"ft_corridor_segment", "ft_corridor_segment_member"} <= tables
    assert loaded.compatibility_warnings == ()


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


def test_loader_marks_legacy_package_without_segment_tables_as_compatible(
    source_paths, tmp_path
):
    from cad2gis.fibre_topology.package import load_topology_package, write_topology_package

    dataset = assemble_topology(parse_source_bundle(source_paths), project_code="EJA01-MRJ01")
    destination = tmp_path / "legacy-topology"
    write_topology_package(dataset, destination)

    record_path = destination / "fibre_topology.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record.pop("corridor_segments", None)
    record.pop("corridor_segment_members", None)
    serialized = json.dumps(
        record, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ) + "\n"
    record_path.write_text(serialized, encoding="utf-8")
    with sqlite3.connect(destination / "fibre_topology.gpkg") as connection:
        connection.execute(
            "UPDATE ft_dataset SET record_json = ? WHERE record_id = ?",
            (serialized.strip(), dataset.dataset_id),
        )
        connection.execute("DROP TABLE ft_corridor_segment")
        connection.execute("DROP TABLE ft_corridor_segment_member")
        connection.execute(
            "DELETE FROM gpkg_contents WHERE table_name IN "
            "('ft_corridor_segment', 'ft_corridor_segment_member')"
        )
        connection.commit()

    from hashlib import sha256

    manifest_path = destination / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for name in ("fibre_topology.json", "fibre_topology.gpkg"):
        data = (destination / name).read_bytes()
        manifest["files"][name] = {"sha256": sha256(data).hexdigest(), "size": len(data)}
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n",
        encoding="utf-8",
    )

    loaded = load_topology_package(destination)

    assert loaded.dataset.corridor_segments == ()
    assert loaded.dataset.corridor_segment_members == ()
    assert loaded.compatibility_warnings == ("CORRIDOR_SEGMENTS_UNAVAILABLE",)

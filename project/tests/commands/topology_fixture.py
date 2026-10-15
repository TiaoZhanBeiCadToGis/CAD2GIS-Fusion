"""Small hand-defined native topology packages, never reference-project data."""

import hashlib
from uuid import UUID

from cad2gis.fibre_topology.models import (
    Cable,
    CableTube,
    ClaimEvidence,
    ConnectionState,
    CorridorMember,
    CorridorSegment,
    CorridorSegmentMember,
    EvidenceRef,
    Fibre,
    FibreEndpoint,
    QualityIssue,
    RelationStatus,
    ServiceState,
    Splice,
    Termination,
    TopologyDataset,
)
from cad2gis.fibre_topology.package import write_topology_package
from shapely.geometry import LineString

PROJECT = UUID("0b7616e7-e2c4-4618-98dc-4a81145b6e74")


def native_case(
    root,
    *,
    first_code="C-A",
    splice_status="CONFIRMED",
    terminals=True,
    crs="EPSG:3857",
    issue_severity="WARNING",
):
    a, b = first_code, "C-B"
    fa, fb = f"{a}:T01:F01", f"{b}:T01:F01"
    status = RelationStatus(splice_status)
    dataset = TopologyDataset(
        dataset_id="native-test-v1",
        schema_version="1.0",
        project_code="TEST",
        source_digest="a" * 64,
        cables=(
            Cable(
                a,
                "ROOT",
                "BPE-MID",
                2,
                used=None,
                available=None,
                geometry_wkb_hex=LineString([(0, 0), (2, 0)]).wkb_hex,
                geometry_crs=crs,
            ),
            Cable(
                b,
                "BPE-MID",
                "PBO-END",
                None,
                geometry_wkb_hex=LineString([(1, 0), (3, 0)]).wkb_hex,
                geometry_crs=crs,
            ),
        ),
        tubes=(CableTube(a, 1, 1, 12), CableTube(b, 1, 1, 12)),
        fibres=(
            Fibre(
                fa,
                a,
                1,
                1,
                1,
                ServiceState.IN_SERVICE,
                ConnectionState.SPLICED,
                RelationStatus.CONFIRMED,
            ),
            Fibre(
                fb,
                b,
                1,
                1,
                None,
                ServiceState.UNKNOWN,
                ConnectionState.SPLICED,
                RelationStatus.CONFIRMED,
            ),
        ),
        endpoints=(
            FibreEndpoint("EA0", fa, "ORIGIN", "ROOT", RelationStatus.CONFIRMED),
            FibreEndpoint("EA1", fa, "EXTREMITY", "BPE-MID", RelationStatus.CONFIRMED),
            FibreEndpoint("EB0", fb, "ORIGIN", "BPE-MID", RelationStatus.CONFIRMED),
            FibreEndpoint("EB1", fb, "EXTREMITY", "PBO-END", RelationStatus.CONFIRMED),
        ),
        splices=(Splice("S1", "BPE-MID", "EA1", "EB0", "EPISSURE", status),),
        terminations=(
            (
                Termination("T0", "EA0", "ROOT", status=RelationStatus.CONFIRMED),
                Termination("T1", "EB1", "PBO-END", status=RelationStatus.CONFIRMED),
            )
            if terminals
            else ()
        ),
        corridor_members=(
            CorridorMember("COR1", a, overlap_key="shared"),
            CorridorMember("COR1", b, overlap_key="shared"),
        ),
        corridor_segments=(
            CorridorSegment(
                "SEG1",
                LineString([(1, 0), (2, 0)]).wkb_hex,
                1.0,
                "GEOMETRY_OVERLAP",
                RelationStatus.CANDIDATE,
            ),
        ),
        corridor_segment_members=(
            CorridorSegmentMember("SEG1", a, 1.0, 2.0, "FORWARD"),
            CorridorSegmentMember("SEG1", b, 0.0, 1.0, "FORWARD"),
        ),
        evidence=(
            EvidenceRef(
                "E1",
                "XLSX",
                "public.xlsx",
                sheet_name="Splices",
                cell_range="A2:D2",
                field_name="connection",
                raw_value="S1",
                review_status="CONFIRMED",
            ),
        ),
        claim_evidence=(ClaimEvidence("splice", "S1", "connection", "E1"),),
        issues=(
            QualityIssue(
                "Q1",
                "CAPACITY_UNKNOWN",
                issue_severity,
                "cable",
                b,
                "Capacity not recorded",
                ("E1",),
            ),
        ),
        node_attributes={
            "ROOT": {},
            "BPE-MID": {"TYPE": "BPE"},
            "PBO-END": {"TYPE": "PBO"},
        },
    )
    write_topology_package(dataset, root)
    locators = [
        ("CABLE", a),
        ("CABLE", b),
        ("NODE", "ROOT"),
        ("NODE", "BPE-MID"),
        ("NODE", "PBO-END"),
        ("FIBRE", fa),
        ("FIBRE", fb),
        ("ENDPOINT", "EA0"),
        ("ENDPOINT", "EA1"),
        ("ENDPOINT", "EB0"),
        ("ENDPOINT", "EB1"),
        ("SPLICE", "S1"),
        ("TERMINATION", "T0"),
        ("TERMINATION", "T1"),
        ("CORRIDOR", "COR1"),
        ("CORRIDOR_SEGMENT", "SEG1"),
        ("EVIDENCE", "E1"),
        ("ISSUE", "Q1"),
        ("TUBE", f"{a}:1"),
        ("TUBE", f"{b}:1"),
    ]
    registry = {
        "project_uuid": str(PROJECT),
        "dataset_id": "assigned-topology-v1",
        "entries": [
            {
                "kind": kind,
                "locator": locator,
                "native_id": f"persistent-{index}",
                "object_type": kind,
            }
            for index, (kind, locator) in enumerate(locators)
        ],
    }
    return dataset, registry


def hashes(root):
    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.iterdir()
        if p.is_file()
    }

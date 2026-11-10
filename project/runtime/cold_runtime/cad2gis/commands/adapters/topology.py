"""Read-only native topology projection and evidence-bounded query adaptation.

Source codes are locators in a caller-maintained identity map, never identities.
Only explicit confirmed connections enter tracing; geometric overlap remains a
candidate shared corridor. No source, mapping, geometry or review file is edited.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from cad2gis.scene.models import (
    EngineeringObject,
    EngineeringPackage,
    EvidenceRecord,
    IssueRecord,
    SceneManifest,
    SourceRecord,
    TopologyRelation,
    VersionSet,
    fingerprint,
)

from ..bindings import IdentityBindings, TopologyIdentityMap
from ..models import Page, ValidationSummary
from ..real import ReadSnapshot, SnapshotError
from ..v1_1 import NativeEntityRef, NativeTopologyData
from .survey import _sha, geometry_record, reject_hidden_assignment


def _strict_json(payload):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate source JSON key")
            result[key] = value
        return result

    def nonfinite(value):
        raise ValueError("non-finite source JSON number")

    return json.loads(payload, object_pairs_hook=pairs, parse_constant=nonfinite)


def _verified_json(root, name, entry):
    payload = (root / name).read_bytes()
    if (
        hashlib.sha256(payload).hexdigest() != entry["sha256"]
        or len(payload) != entry["size"]
    ):
        raise SnapshotError("INVALID_REQUEST", reason="TOPOLOGY_PAYLOAD_MISMATCH")
    return _strict_json(payload)


def _kind(value):
    return {
        "CABLE_TUBE": "TUBE",
        "FIBRE_ENDPOINT": "ENDPOINT",
        "NODE_EVENT": "EVENT",
    }.get(value.upper(), value.upper())


def _rows(record):
    specifications = (
        ("CABLE", "cables", "cable_code"),
        ("FIBRE", "fibres", "fibre_id"),
        ("ENDPOINT", "endpoints", "endpoint_id"),
        ("SPLICE", "splices", "splice_id"),
        ("TERMINATION", "terminations", "termination_id"),
        ("EVENT", "node_events", "event_id"),
        ("ROUTE", "routes", "route_id"),
        ("CORRIDOR_SEGMENT", "corridor_segments", "segment_id"),
    )
    for kind, collection, key in specifications:
        for row in record.get(collection, []):
            yield kind, row[key], row
    for row in record.get("tubes", []):
        yield "TUBE", f"{row['cable_code']}:{row['tube_no']}", row
    nodes = set(record.get("node_attributes", {}))
    for collection, fields in (
        ("cables", ("origin", "extremity")),
        ("endpoints", ("node_code",)),
        ("splices", ("node_code",)),
        ("terminations", ("node_code",)),
        ("node_events", ("node_code",)),
    ):
        nodes.update(
            row[key]
            for row in record.get(collection, [])
            for key in fields
            if row.get(key)
        )
    for code in sorted(nodes):
        yield "NODE", code, record.get("node_attributes", {}).get(code, {})
    for code in sorted({x["corridor_id"] for x in record.get("corridor_members", [])}):
        yield (
            "CORRIDOR",
            code,
            {
                "members": [
                    x for x in record["corridor_members"] if x["corridor_id"] == code
                ]
            },
        )


def _crs(record, confirmed):
    from pyproj import CRS

    spatial = [x for x in record.get("cables", []) if x.get("geometry_wkb_hex")]
    declarations = [
        CRS.from_user_input(x["geometry_crs"]) if x.get("geometry_crs") else None
        for x in spatial
    ]
    known = [x for x in declarations if x is not None]
    if known and any(not x.equals(known[0]) for x in known):
        raise SnapshotError("CRS_REQUIRED", reason="MIXED_SOURCE_CRS")
    missing = not known or any(x is None for x in declarations)
    if confirmed and missing:
        raise SnapshotError("CRS_REQUIRED", reason="SOURCE_CRS_MISSING")
    return None if missing else known[0].to_string()


def prepare_topology_identity_map(directory, bindings, *, input_role):
    """Explicit import step: return new opaque IDs for the caller to persist.

    Store the result outside the native package, reopen it for every subsequent
    read, and update locator values through an explicit rename migration. This
    function is never called by RealCommandProvider or by a READ adapter.
    """
    from cad2gis.fibre_topology.package import (
        TopologyPackageError,
        load_topology_package,
    )

    try:
        if input_role not in {"PUBLIC_INPUT", "EXISTING_NETWORK_REVIEW"}:
            raise SnapshotError(
                "INVALID_REQUEST", reason="TOPOLOGY_INPUT_ROLE_REQUIRED"
            )
        package = load_topology_package(Path(directory))
        root = package.directory
        record = _verified_json(
            root,
            "fibre_topology.json",
            package.manifest["files"]["fibre_topology.json"],
        )
        quality = _verified_json(
            root,
            "quality_report.json",
            package.manifest["files"]["quality_report.json"],
        )
        if not re.fullmatch(r"1\.[0-9]+", str(record.get("schema_version", ""))):
            raise SnapshotError(
                "VERSION_CONFLICT", reason="TOPOLOGY_SCHEMA_UNSUPPORTED"
            )
        locators = [(kind, locator) for kind, locator, _ in _rows(record)]
        locators.extend(
            ("EVIDENCE", x["evidence_id"]) for x in record.get("evidence", [])
        )
        locators.extend(("ISSUE", x["issue_id"]) for x in quality)
        result = TopologyIdentityMap(
            project_uuid=bindings.project_uuid,
            dataset_id=bindings.dataset_id,
            input_role=input_role,
            entries=[
                {
                    "kind": kind,
                    "locator": locator,
                    "native_id": str(uuid4()),
                    "object_type": kind,
                }
                for kind, locator in locators
            ],
        )
        if _sha(root / "manifest.json") != package.fingerprint:
            raise SnapshotError(
                "VERSION_CONFLICT", reason="TOPOLOGY_CHANGED_DURING_READ"
            )
        return result
    except SnapshotError:
        raise
    except (TopologyPackageError, OSError, ValueError, KeyError, TypeError) as exc:
        raise SnapshotError("INVALID_REQUEST", reason="TOPOLOGY_INPUT_INVALID") from exc


def read_topology_snapshot(
    directory: str | Path,
    bindings: IdentityBindings,
    identities: TopologyIdentityMap,
    *,
    sample_kind: Literal["REAL", "SYNTHETIC_TEST"],
    input_role: Literal["PUBLIC_INPUT", "EXISTING_NETWORK_REVIEW"],
    ruleset_version: str,
    crs_confirmed: bool = False,
) -> ReadSnapshot:
    from shapely import from_wkb
    from shapely.errors import ShapelyError

    from cad2gis.fibre_topology.package import (
        TopologyPackageError,
        load_topology_package,
    )
    from cad2gis.fibre_topology.query import FibreTopologyQuery

    try:
        identities = TopologyIdentityMap.model_validate(identities.to_record())
        if (identities.project_uuid, identities.dataset_id) != (
            bindings.project_uuid,
            bindings.dataset_id,
        ):
            raise SnapshotError(
                "CONTEXT_MISMATCH", reason="IDENTITY_MAP_SCOPE_MISMATCH"
            )
        if input_role not in {"PUBLIC_INPUT", "EXISTING_NETWORK_REVIEW"}:
            raise SnapshotError(
                "INVALID_REQUEST", reason="TOPOLOGY_INPUT_ROLE_REQUIRED"
            )
        if input_role != identities.input_role:
            raise SnapshotError("CONTEXT_MISMATCH", reason="IDENTITY_MAP_ROLE_MISMATCH")
        native = load_topology_package(Path(directory))
        root = native.directory
        manifest_bytes = (root / "manifest.json").read_bytes()
        if (
            hashlib.sha256(manifest_bytes).hexdigest() != native.fingerprint
            or _strict_json(manifest_bytes) != native.manifest
        ):
            raise SnapshotError(
                "VERSION_CONFLICT", reason="TOPOLOGY_CHANGED_DURING_READ"
            )
        record = _verified_json(
            root, "fibre_topology.json", native.manifest["files"]["fibre_topology.json"]
        )
        quality_records = _verified_json(
            root, "quality_report.json", native.manifest["files"]["quality_report.json"]
        )
        if not re.fullmatch(r"1\.[0-9]+", str(record.get("schema_version", ""))):
            raise SnapshotError(
                "VERSION_CONFLICT", reason="TOPOLOGY_SCHEMA_UNSUPPORTED"
            )
        for key in (
            "schema_version",
            "project_code",
            "source_digest",
            "publication_status",
        ):
            if native.manifest.get(key) != record.get(key):
                raise SnapshotError(
                    "INVALID_REQUEST", reason="TOPOLOGY_MANIFEST_MISMATCH"
                )
        crs = _crs(record, crs_confirmed)
        registry = {(x.kind, x.locator): x for x in identities.entries}
        entities = []
        objects, evidence, issues, relations = [], [], [], []
        native_refs = {}
        source_uuid = bindings.resolve("source", "native-topology-json")
        missing = {"ENGINEERING_RULES_NOT_EVALUATED", "SOURCE_LICENSE_NOT_RECORDED"}
        if not crs_confirmed:
            missing.add("CRS_UNCONFIRMED")

        def resolve(kind, locator):
            key = (kind, locator)
            if key in native_refs:
                return native_refs[key]
            entry = registry.get(key)
            if entry is None:
                raise SnapshotError(
                    "CAPABILITY_UNAVAILABLE",
                    reason="IDENTITY_MAPPING_REQUIRED",
                    kind=kind,
                )
            identity = bindings.resolve(entry.object_type, entry.native_id)
            native_refs[key] = identity
            entities.append(
                NativeEntityRef(
                    kind=kind,
                    locator=locator,
                    object_type=entry.object_type,
                    fw_uuid=identity,
                )
            )
            return identity

        for kind, locator, row in _rows(record):
            target = resolve(kind, locator)
            entry = registry[(kind, locator)]
            reject_hidden_assignment(entry.object_type, row)
            geometry = (
                geometry_record(from_wkb(bytes.fromhex(row["geometry_wkb_hex"])))
                if row.get("geometry_wkb_hex")
                else None
            )
            status = row.get("certainty", row.get("status", "CONFIRMED"))
            state = {
                "CONFIRMED": "FACT",
                "UNKNOWN": "UNKNOWN",
                "CANDIDATE": "CANDIDATE",
                "CONFLICT": "UNKNOWN",
            }.get(status, "UNKNOWN")
            if kind == "CORRIDOR":
                state = "CANDIDATE"
            objects.append(
                EngineeringObject(
                    fw_uuid=target,
                    object_type=entry.object_type,
                    state=state,
                    code=locator,
                    source_identity=bindings.identity(
                        entry.object_type, entry.native_id
                    ),
                    geometry=geometry,
                    properties={
                        "native_kind": kind,
                        "native_record": row,
                        "input_role": input_role,
                    },
                )
            )

        by_id = {x.fw_uuid: x for x in objects}
        for row in record.get("evidence", []):
            ev_uuid = resolve("EVIDENCE", row["evidence_id"])
            anchor = bindings.resolve(
                "SOURCE_EVIDENCE", registry[("EVIDENCE", row["evidence_id"])].native_id
            )
            objects.append(
                EngineeringObject(
                    fw_uuid=anchor,
                    object_type="SOURCE_EVIDENCE",
                    state="UNKNOWN",
                    properties={
                        "source_kind": row["source_kind"],
                        "source_file_name": Path(row["source_file"]).name,
                    },
                    evidence_uuids=[ev_uuid],
                )
            )
            evidence.append(
                EvidenceRecord(
                    fw_uuid=ev_uuid,
                    object_uuid=anchor,
                    source_uuid=source_uuid,
                    source_entity_id=row["evidence_id"],
                    field_name=row.get("field_name") or "native_evidence",
                    raw_value=row.get("raw_value"),
                    normalized_value=row.get("normalized_value"),
                    grade="SOURCE_STRUCTURED"
                    if row["source_kind"] in {"XLSX", "GIS", "GPKG"}
                    else "UNKNOWN",
                    confidence=row.get("confidence"),
                    rule_id="NATIVE_SOURCE_RECORD",
                    rule_version=ruleset_version,
                    confirmed=False,
                    native_review_status=row.get("review_status", "UNREVIEWED"),
                    source_file_name=Path(row["source_file"]).name,
                    sheet_name=row.get("sheet_name"),
                    cell_range=row.get("cell_range"),
                    claimed_file_sha256=row.get("file_sha256"),
                )
            )
        ev_by_native = {x.source_entity_id: x.fw_uuid for x in evidence}
        for link in record.get("claim_evidence", []):
            target = native_refs.get((_kind(link["claim_kind"]), link["claim_id"]))
            ev_uuid = ev_by_native.get(link["evidence_id"])
            if ev_uuid is None:
                raise SnapshotError(
                    "INVALID_REQUEST", reason="DANGLING_EVIDENCE_REFERENCE"
                )
            if target in by_id:
                by_id[target].evidence_uuids.append(ev_uuid)
            else:
                missing.add("EVIDENCE_TARGET_MAPPING_REQUIRED")

        def edge(owner_kind, owner, first, second, relation_type, status):
            entry = registry[(owner_kind, owner)]
            owner_uuid = native_refs[(owner_kind, owner)]
            relations.append(
                TopologyRelation(
                    fw_uuid=bindings.resolve(
                        "TOPOLOGY_RELATION", entry.native_id, scope=relation_type
                    ),
                    from_uuid=first,
                    to_uuid=second,
                    relation_type=relation_type,
                    state="FACT" if status == "CONFIRMED" else "UNKNOWN",
                    evidence_uuids=list(by_id[owner_uuid].evidence_uuids),
                    owner_uuid=str(owner_uuid),
                    native_status=status,
                )
            )

        for row in record.get("fibres", []):
            edge(
                "FIBRE",
                row["fibre_id"],
                resolve("CABLE", row["cable_code"]),
                resolve("FIBRE", row["fibre_id"]),
                "CABLE_HAS_FIBRE",
                row["certainty"],
            )
        for row in record.get("endpoints", []):
            edge(
                "ENDPOINT",
                row["endpoint_id"],
                resolve("FIBRE", row["fibre_id"]),
                resolve("ENDPOINT", row["endpoint_id"]),
                "FIBRE_HAS_ENDPOINT",
                row["status"],
            )
        for row in record.get("splices", []):
            edge(
                "SPLICE",
                row["splice_id"],
                resolve("ENDPOINT", row["endpoint_a_id"]),
                resolve("ENDPOINT", row["endpoint_b_id"]),
                "SPLICE_CONNECTS",
                row["status"],
            )
        for row in record.get("terminations", []):
            edge(
                "TERMINATION",
                row["termination_id"],
                resolve("ENDPOINT", row["endpoint_id"]),
                resolve("TERMINATION", row["termination_id"]),
                "ENDPOINT_TERMINATES",
                row["status"],
            )

        query = FibreTopologyQuery(native)
        blocking_native = {x.issue_id for x in query.quality(blocks_design=True)}
        for row in quality_records:
            target = native_refs.get((_kind(row["object_kind"]), row["object_id"]))
            evs = [
                ev_by_native[x]
                for x in row.get("evidence_ids", [])
                if x in ev_by_native
            ]
            if len(evs) != len(row.get("evidence_ids", [])):
                missing.add("ISSUE_EVIDENCE_MAPPING_REQUIRED")
            if target is None:
                missing.add("QUALITY_TARGET_MAPPING_REQUIRED")
            blocking = row["issue_id"] in blocking_native or row[
                "severity"
            ].upper() in {"BLOCKER", "CRITICAL", "FATAL"}
            issues.append(
                IssueRecord(
                    fw_uuid=resolve("ISSUE", row["issue_id"]),
                    rule_id=row["code"],
                    severity="BLOCKER"
                    if blocking
                    else (
                        row["severity"].upper()
                        if row["severity"].upper() in {"INFO", "WARNING", "ERROR"}
                        else "WARNING"
                    ),
                    object_uuids=[target] if target is not None else [],
                    evidence_uuids=evs,
                    blocks_publication=blocking,
                    message_key="issue.native_topology",
                    native_issue=row,
                )
            )
        sources = [
            SourceRecord(
                source_uuid=bindings.resolve(
                    "source",
                    "native-topology-json"
                    if name == "fibre_topology.json"
                    else f"native-topology:{name}",
                ),
                identity=bindings.identity(
                    "source",
                    "native-topology-json"
                    if name == "fibre_topology.json"
                    else f"native-topology:{name}",
                ),
                sha256=entry["sha256"],
                license="NOT_RECORDED",
                captured_at="NOT_RECORDED",
                source_crs=crs,
                project_crs=crs,
                object_count=len(objects) if name == "fibre_topology.json" else 0,
                transformation="NATIVE_TOPOLOGY_READ_PROJECTION",
                confirmed=False,
            )
            for name, entry in sorted(native.manifest["files"].items())
        ]
        package = EngineeringPackage(
            manifest=SceneManifest(
                project_uuid=bindings.project_uuid,
                scene_uuid=bindings.resolve("scene", "native-topology"),
                sample_kind=sample_kind,
                project_crs=crs,
                crs_confirmed=crs_confirmed,
                input_role=input_role,
                versions=VersionSet(
                    ruleset=ruleset_version,
                    producer="FiberWeave-G1-1.1",
                    source_profile="native-topology",
                ),
                sources=sources,
                missing_items=sorted(missing),
            ),
            objects=objects,
            topology=relations,
            evidence=evidence,
            issues=issues,
        )
        if _sha(root / "manifest.json") != native.fingerprint or any(
            _sha(root / name) != x["sha256"]
            or (root / name).stat().st_size != x["size"]
            for name, x in native.manifest["files"].items()
        ):
            raise SnapshotError(
                "VERSION_CONFLICT", reason="TOPOLOGY_CHANGED_DURING_READ"
            )
        blockers = [x.fw_uuid for x in issues if x.blocks_publication]
        return ReadSnapshot(
            package=package,
            native_topology=NativeTopologyData(
                dataset_record=record,
                quality_records=quality_records,
                entities=entities,
            ),
            project_validation=ValidationSummary(status="PASS"),
            design_validation=ValidationSummary(
                status="FAIL" if blockers else "UNVERIFIABLE",
                blocking_count=len(blockers),
                issue_uuids=blockers,
            ),
            project_missing_items=[] if crs_confirmed else ["CRS_UNCONFIRMED"],
            design_missing_items=sorted(missing),
            source_binding={
                "topology_manifest_sha256": native.fingerprint,
                "identity_map_fingerprint": fingerprint(identities),
                "native_schema_version": record["schema_version"],
            },
        )
    except SnapshotError:
        raise
    except (
        TopologyPackageError,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        ShapelyError,
    ) as exc:
        raise SnapshotError("INVALID_REQUEST", reason="TOPOLOGY_INPUT_INVALID") from exc


def _query(snapshot):
    from cad2gis.fibre_topology.package import (
        TopologyPackage,
        _dataset_from_record,
        _quality_issue_from_record,
    )
    from cad2gis.fibre_topology.query import FibreTopologyQuery

    native = snapshot.native_topology
    dataset = _dataset_from_record(native.dataset_record)
    package = TopologyPackage(
        Path("."),
        dataset,
        {},
        tuple(_quality_issue_from_record(x) for x in native.quality_records),
        "detached",
    )
    return FibreTopologyQuery(package)


def run_topology_query(snapshot, command, parameters):
    """Use the exact detached dataset already checked by the request guard."""
    from cad2gis.fibre_topology.models import _to_record

    native = snapshot.native_topology
    if native is None:
        raise SnapshotError("CAPABILITY_UNAVAILABLE")
    refs = {(x.kind, x.locator): x.fw_uuid for x in native.entities}
    by_uuid = {x.fw_uuid: x for x in native.entities}

    def locator(field, kind):
        row = by_uuid.get(UUID(parameters[field]))
        if row is None:
            raise SnapshotError("NOT_FOUND", field=field)
        if row.kind != kind:
            raise SnapshotError(
                "INVALID_REQUEST", field=field, reason="OBJECT_KIND_MISMATCH"
            )
        return row.locator

    query = _query(snapshot)
    if command == "topology.issues":
        ids = {
            refs[("ISSUE", x.issue_id)]
            for x in query.quality(
                **{
                    k: v
                    for k, v in parameters.items()
                    if k not in {"offset", "limit", "severity", "blocks_design"}
                }
            )
        }
        rows = sorted(
            (
                x
                for x in snapshot.package.issues
                if x.fw_uuid in ids
                and (
                    parameters["severity"] is None
                    or x.severity == parameters["severity"]
                )
                and (
                    parameters["blocks_design"] is None
                    or x.blocks_publication == parameters["blocks_design"]
                )
            ),
            key=lambda x: str(x.fw_uuid),
        )
        offset, limit = parameters["offset"], parameters["limit"]
        end = offset + limit
        return {"items": [x.to_record() for x in rows[offset:end]]}, Page(
            offset=offset,
            limit=limit,
            total=len(rows),
            next_offset=end if end < len(rows) else None,
        )
    if command == "fibre.trace":
        fibre_id = locator("fibre_uuid", "FIBRE")
        return _trace(snapshot, query, refs, fibre_id, parameters["direction"]), None
    cable = locator("cable_uuid", "CABLE")
    cable_uuid = str(refs[("CABLE", cable)])
    if command == "capacity.inspect":
        ledger = _to_record(query.capacity_ledger(cable))
        ledger.pop("cable_code")
        summary = _to_record(query.object_details(cable).capacity)
        summary.pop("cable_code")
        return {"cable_uuid": cable_uuid, "ledger": ledger, "summary": summary}, None
    if command == "fibre.inspect":
        matrix = query.fibre_matrix(cable).to_record()
        for tube in matrix["tubes"]:
            for fibre in tube["fibres"]:
                fibre["fw_uuid"] = str(refs[("FIBRE", fibre.pop("fibre_id"))])
        return {
            "cable_uuid": cable_uuid,
            "capacity": matrix["capacity"],
            "tubes": matrix["tubes"],
        }, None
    if command == "corridor.inspect":
        return _corridor(snapshot, query, refs, cable), None
    raise SnapshotError("COMMAND_NOT_FOUND")


def _trace(snapshot, query, refs, fibre_id, direction):
    from dataclasses import replace

    from cad2gis.fibre_topology.graph import (
        _endpoint_for_role,
        _other_endpoint,
        _other_side,
        build_fibre_graph,
        trace_fibre,
    )
    from cad2gis.fibre_topology.models import RelationStatus

    dataset = query.dataset
    confirmed_fibres = {
        x.fibre_id for x in dataset.fibres if x.certainty is RelationStatus.CONFIRMED
    }
    safe = replace(
        dataset,
        endpoints=tuple(
            x
            for x in dataset.endpoints
            if x.status is RelationStatus.CONFIRMED and x.fibre_id in confirmed_fibres
        ),
        terminations=tuple(
            x for x in dataset.terminations if x.status is RelationStatus.CONFIRMED
        ),
    )
    graph = build_fibre_graph(safe)
    result = trace_fibre(graph, fibre_id, direction=direction)
    status = {
        "COMPLETE": "PASS",
        "PARTIAL": "UNVERIFIABLE",
        "AMBIGUOUS": "FAIL",
        "CONFLICT": "FAIL",
    }[result.status.value]
    reason = result.stop_reason
    if result.status.value == "COMPLETE":
        # Replay the actual splice sequence for each direction. Cable orientation
        # may reverse at a splice, so the last fibre's end_role is insufficient.
        ends = []
        splices = {x.splice_id: x for x in safe.splices}
        for travel in (
            ("UPSTREAM", "DOWNSTREAM") if direction == "BOTH" else (direction,)
        ):
            leg = trace_fibre(graph, fibre_id, direction=travel)
            entry = _endpoint_for_role(
                graph, fibre_id, "A" if travel == "DOWNSTREAM" else "B"
            )
            for splice_id in leg.issue_ids:
                exit_endpoint = _other_endpoint(graph, entry) if entry else None
                splice = splices.get(splice_id)
                if exit_endpoint is None or splice is None:
                    entry = None
                    break
                entry = graph.endpoints_by_id.get(
                    _other_side(splice, exit_endpoint.endpoint_id)
                )
            exit_endpoint = _other_endpoint(graph, entry) if entry else None
            ends.append(exit_endpoint.endpoint_id if exit_endpoint else None)
        terminal_ids = {x.endpoint_id for x in safe.terminations}
        if not ends or not all(x in terminal_ids for x in ends):
            status, reason = "UNVERIFIABLE", "TERMINATION_UNCONFIRMED"
    members = [
        {"kind": x.member_kind, "fw_uuid": str(refs[(x.member_kind, x.member_id)])}
        for x in result.members
    ]
    touched = {UUID(x["fw_uuid"]) for x in members}
    touched.update(
        refs[("SPLICE", x)] for x in result.issue_ids if ("SPLICE", x) in refs
    )
    evs = {
        ev
        for x in snapshot.package.objects
        if x.fw_uuid in touched
        for ev in x.evidence_uuids
    }
    return {
        "fibre_uuid": str(refs[("FIBRE", fibre_id)]),
        "direction": direction,
        "status": status,
        "native_route_status": result.status.value,
        "stop_reason": reason,
        "members": members,
        "evidence_uuids": [str(x) for x in sorted(evs, key=str)],
        "inferred_connections": [],
    }


def _corridor(snapshot, query, refs, cable):
    from pyproj import CRS
    from shapely import from_wkb

    view = query.corridor(cable)
    segments = []
    crs = (
        CRS.from_user_input(snapshot.package.manifest.project_crs)
        if snapshot.package.manifest.crs_confirmed
        else None
    )
    for row in query.corridor_segments(cable):
        geometry = from_wkb(bytes.fromhex(row.geometry_wkb_hex))
        length = None
        if crs is not None:
            length = (
                abs(crs.get_geod().geometry_length(geometry))
                if crs.is_geographic
                else geometry.length * crs.axis_info[0].unit_conversion_factor
            )
        explicit = query.dataset.evidence_for("corridor_segment", row.segment_id)
        carrier = (
            row.derivation == "INFRASTRUCTURE_EXACT"
            and row.status == "CONFIRMED"
            and any(x.review_status == "CONFIRMED" for x in explicit)
        )
        segments.append(
            {
                "fw_uuid": str(refs[("CORRIDOR_SEGMENT", row.segment_id)]),
                "geometry": geometry_record(geometry).to_record(),
                "length_m": length,
                "legacy_length": row.length_m,
                "derivation": row.derivation,
                "status": row.status,
                "carrier_confirmed": carrier,
                "members": [
                    {
                        "cable_uuid": str(refs[("CABLE", x.cable_code)]),
                        "start_measure": x.start_measure,
                        "end_measure": x.end_measure,
                        "direction": x.direction,
                    }
                    for x in row.members
                ],
            }
        )
    return {
        "cable_uuid": str(refs[("CABLE", cable)]),
        "corridor_uuid": str(refs[("CORRIDOR", view.corridor_id)])
        if view.corridor_id
        else None,
        "cable_uuids": [str(refs[("CABLE", x.cable_code)]) for x in view.members],
        "segments": segments,
        "missing_items": (["CRS_UNCONFIRMED"] if crs is None else [])
        + (["CORRIDOR_SEGMENTS_UNAVAILABLE"] if not segments else []),
    }

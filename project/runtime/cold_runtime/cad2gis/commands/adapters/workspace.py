"""Read legacy engineering workspaces through their validated domain services."""

from __future__ import annotations

import sqlite3
from collections import OrderedDict
from pathlib import Path
from typing import Literal
from weakref import WeakKeyDictionary
from threading import RLock

from cad2gis.scene.models import (
    EIGHT_LAYERS,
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

from ..bindings import IdentityBindings
from ..models import ValidationSummary
from ..real import ReadSnapshot, SnapshotError
from ..v1_1 import RichCandidateSummary
from .survey import geometry_record, json_value, reject_hidden_assignment

_READ_SNAPSHOTS = WeakKeyDictionary()
_READ_CACHE_LIMIT = 4
_READ_CACHE_LOCK = RLock()


def _source_objects(path, bindings, expected_crs=None):
    objects = []
    declared_crs = None
    # Read-only URI: SQLite cannot create a missing source or a journal.
    with sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        spatial = "gpkg_contents" in tables
        if spatial:
            import pyogrio
        for layer in EIGHT_LAYERS:
            if layer not in tables:
                continue
            if spatial:
                frame = pyogrio.read_dataframe(path, layer=layer, fid_as_index=True)
                if not frame.empty and frame.geometry.notna().any():
                    from pyproj import CRS

                    if frame.crs is None or expected_crs is None:
                        raise SnapshotError("CRS_REQUIRED", reason="SOURCE_CRS_MISSING")
                    if not frame.crs.equals(CRS.from_user_input(expected_crs)):
                        raise SnapshotError(
                            "CRS_REQUIRED", reason="SOURCE_CRS_MISMATCH"
                        )
                    declared_crs = frame.crs.to_string()
                rows = [
                    (
                        f"fid:{fid}",
                        {
                            str(k): json_value(v)
                            for k, v in row.items()
                            if k != frame.geometry.name
                        },
                        geometry_record(row.geometry),
                    )
                    for fid, row in frame.iterrows()
                ]
            else:
                cursor = connection.execute(
                    f'SELECT rowid, * FROM "{layer}" ORDER BY rowid'
                )
                names = [column[0] for column in cursor.description][1:]
                rows = [
                    (
                        f"fid:{row[0]}",
                        {k: json_value(v) for k, v in zip(names, row[1:])},
                        None,
                    )
                    for row in cursor
                ]
            for native_id, properties, geometry in rows:
                reject_hidden_assignment(layer, properties)
                objects.append(
                    EngineeringObject(
                        fw_uuid=bindings.resolve(layer, native_id),
                        object_type=layer,
                        state="UNKNOWN"
                        if properties.get("input_role") == "TEST_ASSUMPTION"
                        else "FACT",
                        code=properties.get("CODE"),
                        source_identity=bindings.identity(layer, native_id),
                        properties=properties,
                        geometry=geometry,
                    )
                )
    return objects, declared_crs


def read_workspace_snapshot(path, bindings, *, sample_kind, crs_confirmed=False) -> ReadSnapshot:
    """Keep the content/version boundary while avoiding unchanged projections."""
    from cad2gis.design.engineering_workspace import EngineeringWorkspaceError, workspace_content_signature
    try:
        before = workspace_content_signature(path, include_review=True)
        key = (before, sample_kind, crs_confirmed, bindings.project_uuid,
               bindings.dataset_id, bindings.scene_uuid, _source_objects)
        with _READ_CACHE_LOCK:
            cache = _READ_SNAPSHOTS.get(bindings)
            cached = cache.get(key) if cache is not None and before is not None else None
            if cached is not None:
                cache.move_to_end(key)
        result = cached.model_copy(deep=True) if cached is not None else _read_workspace_snapshot(
            path, bindings, sample_kind=sample_kind, crs_confirmed=crs_confirmed)
        if workspace_content_signature(path, include_review=True) != before:
            raise SnapshotError("VERSION_CONFLICT", reason="WORKSPACE_CHANGED_DURING_READ")
        if before is not None:
            entry = cached if cached is not None else result.model_copy(deep=True)
            with _READ_CACHE_LOCK:
                cache = _READ_SNAPSHOTS.setdefault(bindings, OrderedDict())
                cache[key] = entry
                cache.move_to_end(key)
                while len(cache) > _READ_CACHE_LIMIT:
                    cache.popitem(last=False)
        return result
    except EngineeringWorkspaceError as exc:
        raise SnapshotError("VERSION_CONFLICT", reason=exc.code) from exc
    except SnapshotError:
        raise
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        raise SnapshotError("INVALID_REQUEST", reason="WORKSPACE_INPUT_INVALID") from exc


def _read_workspace_snapshot(
    path: str | Path,
    bindings: IdentityBindings,
    *,
    sample_kind: Literal["REAL", "SYNTHETIC_TEST"],
    crs_confirmed: bool = False,
) -> ReadSnapshot:
    from pyogrio.errors import DataLayerError, DataSourceError

    from cad2gis.design.engineering_workspace import EngineeringWorkspaceError
    from cad2gis.design.engineering_workspace_review import (
        read_engineering_review_snapshot,
    )
    from cad2gis.design.review import ReviewError

    try:
        reviewed = read_engineering_review_snapshot(path)
        workspace = reviewed.workspace
        source_uuid = bindings.resolve("source", "workspace-public-facts")
        objects, source_crs = _source_objects(
            workspace.source_gpkg, bindings, workspace.output_crs
        )
        evidence = []
        issues = []
        relations = []
        rich_candidates = []
        unresolved = set()
        if any(x.properties.get("input_role") == "TEST_ASSUMPTION" for x in objects):
            unresolved.add("RESOURCE_ASSUMPTIONS_UNCONFIRMED")
        for option, scenario in zip(workspace.options, reviewed.scenarios):
            scope = option.option_key
            source = bindings.resolve("source", "workspace-option", scope=scope)
            option_uuid = bindings.resolve("option", scope)
            objects.append(
                EngineeringObject(
                    fw_uuid=option_uuid,
                    object_type="DESIGN_OPTION",
                    state="CANDIDATE",
                    code=scope,
                    properties={
                        "option_key": scope,
                        "legacy_scenario_id": scenario.scenario_id,
                        "option_revision": reviewed.option_revisions[scope],
                        "scorecard": dict(option.scorecard),
                    },
                )
            )
            native_objects = {
                x.candidate_id: bindings.resolve(
                    "candidate", x.candidate_id, scope=scope
                )
                for x in scenario.candidate_objects
            }
            for candidate in scenario.candidate_objects:
                object_uuid = native_objects[candidate.candidate_id]
                ev_uuid = bindings.resolve(
                    "candidate-evidence", candidate.candidate_id, scope=scope
                )
                evidence.append(
                    EvidenceRecord(
                        fw_uuid=ev_uuid,
                        object_uuid=object_uuid,
                        source_uuid=source,
                        source_entity_id=candidate.candidate_id,
                        field_name="candidate_proposal",
                        grade="UNKNOWN",
                        raw_value=None,
                        normalized_value=None,
                        rule_id=candidate.generation_rule,
                        rule_version=scenario.rule_version,
                        confirmed=False,
                        source_refs=list(candidate.source_objects),
                    )
                )
                objects.append(
                    EngineeringObject(
                        fw_uuid=object_uuid,
                        object_type=candidate.feature_type,
                        state="CANDIDATE",
                        code=candidate.code,
                        geometry=geometry_record(candidate.proposed_geometry),
                        source_identity=bindings.identity(
                            "candidate", candidate.candidate_id, scope=scope
                        ),
                        properties={
                            **candidate.attributes,
                            "legacy_candidate_id": candidate.candidate_id,
                            "option_key": scope,
                            "review_status": candidate.design_status.value,
                            "generation_rule": candidate.generation_rule,
                            "design_reason": candidate.design_reason,
                        },
                        evidence_uuids=[ev_uuid],
                    )
                )
                for index, constraint in enumerate(candidate.constraint_results):
                    if constraint.status.value in {"PASS", "NOT_APPLICABLE"}:
                        continue
                    blocking = constraint.hard_constraint
                    unresolved.add(constraint.rule_id)
                    issues.append(
                        IssueRecord(
                            fw_uuid=bindings.resolve(
                                "issue",
                                f"{candidate.candidate_id}:{index}",
                                scope=scope,
                            ),
                            rule_id=constraint.rule_id,
                            severity="BLOCKER" if blocking else "WARNING",
                            object_uuids=[object_uuid],
                            evidence_uuids=[ev_uuid],
                            blocks_publication=blocking,
                            message_key="issue.legacy_constraint",
                            legacy_status=constraint.status.value,
                            legacy_message=constraint.message,
                            legacy_details=constraint.to_record()["details"],
                            option_key=scope,
                        )
                    )
            # Candidate relations only become typed edges when both endpoints
            # refer to known candidate objects. Unresolved source references stay
            # as opaque candidate records, rather than invented source objects.
            for relation in scenario.candidate_relations:
                identity = bindings.resolve(
                    "candidate-relation", relation.candidate_id, scope=scope
                )
                first, second = (
                    native_objects.get(relation.source_object_id),
                    native_objects.get(relation.target_object_id),
                )
                ev_uuid = bindings.resolve(
                    "relation-evidence", relation.candidate_id, scope=scope
                )
                record = relation.to_record()
                evidence.append(
                    EvidenceRecord(
                        fw_uuid=ev_uuid,
                        object_uuid=identity,
                        source_uuid=source,
                        source_entity_id=relation.candidate_id,
                        field_name="relation_proposal",
                        grade="UNKNOWN",
                        rule_id=relation.generation_rule,
                        rule_version=relation.rule_version,
                        confidence=relation.confidence,
                        confirmed=False,
                        source_refs=list(relation.source_objects),
                    )
                )
                if first is not None and second is not None:
                    relations.append(
                        TopologyRelation(
                            fw_uuid=identity,
                            from_uuid=first,
                            to_uuid=second,
                            relation_type=relation.relation_type,
                            state="CANDIDATE",
                            legacy_candidate_id=relation.candidate_id,
                            option_key=scope,
                            review_status=relation.design_status.value,
                            evidence_uuids=[ev_uuid],
                            attributes=record["attributes"],
                            extensions=record["extensions"],
                            legacy_proposal=record,
                        )
                    )
                else:
                    objects.append(
                        EngineeringObject(
                            fw_uuid=identity,
                            object_type="RELATION_CANDIDATE",
                            state="CANDIDATE",
                            properties={
                                "legacy_candidate_id": relation.candidate_id,
                                "option_key": scope,
                                "source_ref": relation.source_object_id,
                                "target_ref": relation.target_object_id,
                                "relation_type": relation.relation_type,
                                "review_status": relation.design_status.value,
                                "legacy_proposal": record,
                            },
                            evidence_uuids=[ev_uuid],
                        )
                    )
                    unresolved.add("RELATION_ENDPOINT_MAPPING_REQUIRED")
                for index, constraint in enumerate(relation.constraint_results):
                    if constraint.status.value in {"PASS", "NOT_APPLICABLE"}:
                        continue
                    unresolved.add(constraint.rule_id)
                    issues.append(
                        IssueRecord(
                            fw_uuid=bindings.resolve(
                                "relation-issue",
                                f"{relation.candidate_id}:{index}",
                                scope=scope,
                            ),
                            rule_id=constraint.rule_id,
                            severity="BLOCKER"
                            if constraint.hard_constraint
                            else "WARNING",
                            object_uuids=[identity],
                            evidence_uuids=[ev_uuid],
                            blocks_publication=constraint.hard_constraint,
                            message_key="issue.legacy_constraint",
                            legacy_status=constraint.status.value,
                            legacy_message=constraint.message,
                            legacy_details=constraint.to_record()["details"],
                            option_key=scope,
                        )
                    )
            rich_candidates.append(
                RichCandidateSummary(
                    candidate_uuid=option_uuid,
                    objective=str(option.candidate_package.get("objective", scope)),
                    route_segment_uuids=[],
                    object_uuids=list(native_objects.values()),
                    evidence_uuids=[
                        x.fw_uuid for x in evidence if x.source_uuid == source
                    ],
                    metrics={"new_length_m": None, "reuse_length_m": None},
                    missing_items=[
                        "CANDIDATE_LENGTH_METRICS_UNAVAILABLE",
                        "ENGINEERING_RULES_NOT_EVALUATED",
                    ],
                    constraint_status="FAIL"
                    if option.scorecard.get("hard_failure_codes")
                    else "UNVERIFIABLE",
                    native_scorecard=dict(option.scorecard),
                    sample_kind=sample_kind,
                )
            )
        missing = sorted(
            unresolved
            | {
                "ENGINEERING_RULES_NOT_EVALUATED",
                "CANDIDATE_LENGTH_METRICS_UNAVAILABLE",
            }
        )
        crs_confirmed = (
            crs_confirmed and workspace.map_allowed and workspace.output_crs is not None
        )
        if not crs_confirmed:
            missing.append("CRS_UNCONFIRMED")
        versions = VersionSet(
            ruleset="|".join(sorted({x.rule_version for x in reviewed.scenarios})),
            producer="FiberWeave-G1-1.0",
            source_profile=workspace.project_id,
        )
        source_records = [
            SourceRecord(
                source_uuid=source_uuid,
                identity=bindings.identity("source", "workspace-public-facts"),
                sha256=workspace.manifest["files"]["facts/source_facts.gpkg"][
                    "sha256"
                ].lower(),
                license="NOT_RECORDED",
                captured_at="NOT_RECORDED",
                source_crs=source_crs,
                project_crs=workspace.output_crs,
                object_count=sum(x.state in {"FACT", "UNKNOWN"} for x in objects),
                confirmed=False,
            )
        ]
        for option in workspace.options:
            scope = option.option_key
            entry = next(
                x for x in workspace.manifest["options"] if x["option_key"] == scope
            )
            payload_path = entry["paths"]["candidate_package"]
            source_records.append(
                SourceRecord(
                    source_uuid=bindings.resolve(
                        "source", "workspace-option", scope=scope
                    ),
                    identity=bindings.identity(
                        "source", "workspace-option", scope=scope
                    ),
                    sha256=workspace.manifest["files"][payload_path]["sha256"].lower(),
                    license="NOT_RECORDED",
                    captured_at=str(workspace.manifest["generated_at"]),
                    object_count=len(option.scenario.candidate_objects)
                    + len(option.scenario.candidate_relations),
                    transformation="LEGACY_CANDIDATE_PROJECTION",
                    confirmed=False,
                )
            )
        package = EngineeringPackage(
            manifest=SceneManifest(
                project_uuid=bindings.project_uuid,
                scene_uuid=bindings.resolve("scene", workspace.scenario_id),
                sample_kind=sample_kind,
                project_crs=workspace.output_crs,
                crs_confirmed=crs_confirmed,
                versions=versions,
                sources=source_records,
                missing_items=missing,
                legacy_workspace_id=workspace.workspace_id,
                legacy_project_id=workspace.project_id,
            ),
            revision=reviewed.event_count,
            objects=objects,
            topology=relations,
            evidence=evidence,
            issues=issues,
        )
        # Check the source and journal again after adaptation; reading is not locked.
        current = read_engineering_review_snapshot(path)
        if (
            current.journal_digest != reviewed.journal_digest
            or current.workspace.business_digest != workspace.business_digest
            or current.workspace.manifest != workspace.manifest
        ):
            raise SnapshotError(
                "VERSION_CONFLICT", reason="WORKSPACE_CHANGED_DURING_READ"
            )
        blocking = [x.fw_uuid for x in issues if x.blocks_publication]
        return ReadSnapshot(
            package=package,
            rich_candidates=rich_candidates,
            project_validation=ValidationSummary(status="PASS"),
            design_validation=ValidationSummary(
                status="FAIL"
                if any(
                    x.blocks_publication and x.legacy_status in {"FAIL", "ERROR"}
                    for x in issues
                )
                else "UNVERIFIABLE",
                blocking_count=len(blocking),
                issue_uuids=blocking,
            ),
            project_missing_items=[] if crs_confirmed else ["CRS_UNCONFIRMED"],
            design_missing_items=missing,
            source_binding={
                "workspace_manifest_fingerprint": fingerprint(dict(workspace.manifest)),
                "workspace_schema_version": workspace.manifest["schema_version"],
                "workspace_warnings": list(workspace.warnings),
                "workspace_business_digest": workspace.business_digest,
                "journal_digest": reviewed.journal_digest,
                "option_revisions": dict(reviewed.option_revisions),
            },
        )
    except SnapshotError:
        raise
    except (EngineeringWorkspaceError, ReviewError) as exc:
        raise SnapshotError("VERSION_CONFLICT", reason=exc.code) from exc
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        sqlite3.Error,
        DataLayerError,
        DataSourceError,
    ) as exc:
        raise SnapshotError(
            "INVALID_REQUEST", reason="WORKSPACE_INPUT_INVALID"
        ) from exc

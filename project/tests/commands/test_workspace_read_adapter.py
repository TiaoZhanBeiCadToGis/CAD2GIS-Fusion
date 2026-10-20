import hashlib
from uuid import UUID

import pytest
from cad2gis.commands.bindings import IdentityBindings
from cad2gis.commands.real import RealCommandProvider
from tests.commands.test_real_read_provider import request
from tests.design.test_engineering_workspace_review import _workspace
from tests.design.test_engineering_workspace_review import eja02_design as _eja02_design

eja02_design = _eja02_design


def test_workspace_explicit_resource_assumptions_remain_unknown(tmp_path):
    import sqlite3

    from cad2gis.commands.adapters.workspace import _source_objects

    path = tmp_path / "public.sqlite"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE PTECH (CODE TEXT, input_role TEXT)")
        connection.execute(
            "INSERT INTO PTECH VALUES (?, ?)", ("PTECH-1", "TEST_ASSUMPTION")
        )
    objects, _ = _source_objects(
        path, IdentityBindings(UUID(int=123), "workspace-dataset")
    )
    assert objects[0].state == "UNKNOWN"


@pytest.mark.parametrize("column", ["bpe_code", "BpE_CoDe", " BPE_CODE "])
def test_workspace_hidden_assignment_column_alias_is_rejected(tmp_path, column):
    import sqlite3

    from cad2gis.commands.adapters.workspace import _source_objects
    from cad2gis.commands.real import SnapshotError

    path = tmp_path / "public.sqlite"
    with sqlite3.connect(path) as connection:
        connection.execute(f'CREATE TABLE IMB (CODE TEXT, "{column}" TEXT)')
        connection.execute("INSERT INTO IMB VALUES (?, ?)", ("IMB-1", "HIDDEN"))
    with pytest.raises(SnapshotError) as exc:
        _source_objects(path, IdentityBindings(UUID(int=123), "workspace-dataset"))
    assert exc.value.error.details["reason"] == "PUBLIC_TRUTH_LEAKAGE"


def api():
    try:
        from cad2gis.commands.adapters.workspace import read_workspace_snapshot
    except ImportError:
        pytest.fail("G1 read-only workspace adapter is not implemented")
    return read_workspace_snapshot


def hashes(root):
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
    }


def test_workspace_minor_version_change_rejects_old_context_without_writes(
    tmp_path, eja02_design
):
    import json

    root = _workspace(tmp_path, eja02_design)
    bindings = IdentityBindings(UUID(int=123), "workspace-dataset")
    provider = RealCommandProvider(
        lambda: api()(root, bindings, sample_kind="SYNTHETIC_TEST"),
        allowed_channel="SCRIPT",
        actor_id="designer",
    )
    old = provider.context()
    path = root / "workspace_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["schema_version"] = "1.9"
    manifest["future_metadata"] = {"preserve": True}
    path.write_text(json.dumps(manifest), encoding="utf-8")
    before = hashes(root)
    result = provider.request(request(provider, "selection.inspect", context=old))
    assert result.status == "FAILED"
    assert result.error.code == "VERSION_CONFLICT"
    assert (
        provider.request(request(provider, "selection.inspect")).status == "SUCCEEDED"
    )
    assert hashes(root) == before


def test_corrupt_review_journal_is_rejected_without_cache_repair(
    tmp_path, eja02_design
):
    from cad2gis.commands.real import SnapshotError

    root = _workspace(tmp_path, eja02_design)
    (root / "review/review_journal.jsonl").write_text(
        '{"invalid":true}\n', encoding="utf-8"
    )
    before = hashes(root)
    with pytest.raises(SnapshotError) as exc:
        api()(
            root,
            IdentityBindings(UUID(int=123), "workspace-dataset"),
            sample_kind="SYNTHETIC_TEST",
        )
    assert exc.value.error.details["reason"] == "REVIEW_JOURNAL_INVALID"
    assert hashes(root) == before


def test_workspace_gis_read_failure_uses_safe_transport_error(
    tmp_path, eja02_design, monkeypatch
):
    from cad2gis.commands.adapters import workspace
    from cad2gis.commands.real import SnapshotError
    from pyogrio.errors import DataLayerError

    root = _workspace(tmp_path, eja02_design)
    before = hashes(root)

    def failed_read(*args, **kwargs):
        raise DataLayerError("internal sensitive source path")

    monkeypatch.setattr(workspace, "_source_objects", failed_read)
    with pytest.raises(SnapshotError) as exc:
        api()(
            root,
            IdentityBindings(UUID(int=123), "workspace-dataset"),
            sample_kind="SYNTHETIC_TEST",
        )
    assert exc.value.error.code == "INVALID_REQUEST"
    assert "sensitive" not in str(exc.value.error.to_record())
    assert hashes(root) == before


def test_workspace_read_replays_review_without_repairing_caches(tmp_path, eja02_design):
    from cad2gis.design.engineering_workspace_review import EngineeringReviewSession

    root = _workspace(tmp_path, eja02_design)
    writer = EngineeringReviewSession.open(root)
    option = writer.options()[0]
    candidate = writer.scenario(option).candidate_objects[0].candidate_id
    writer.apply_decision(
        writer.preview_decision(
            option, candidate, "ACCEPT", actor="human", reason="checked"
        )
    )
    cache = root / "review/review_state.json"
    cache.write_text('{"stale":true}', encoding="utf-8")
    before = hashes(root)
    snapshot = api()(
        root,
        IdentityBindings(UUID(int=123), "workspace-dataset"),
        sample_kind="SYNTHETIC_TEST",
    )
    assert snapshot.package.revision == 1
    assert snapshot.source_binding["option_revisions"][option] == 1
    reviewed = [
        x
        for x in snapshot.package.objects
        if x.properties.get("legacy_candidate_id") == candidate
        and x.properties.get("option_key") == option
    ]
    assert len(reviewed) == 1
    assert reviewed[0].properties["review_status"] == "APPROVED"
    assert reviewed[0].state == "CANDIDATE"
    assert snapshot.package.manifest.crs_confirmed is False
    assert hashes(root) == before


def test_any_option_review_invalidates_old_project_context(tmp_path, eja02_design):
    from cad2gis.design.engineering_workspace_review import EngineeringReviewSession

    root = _workspace(tmp_path, eja02_design)
    bindings = IdentityBindings(UUID(int=123), "workspace-dataset")
    p = RealCommandProvider(
        lambda: api()(root, bindings, sample_kind="SYNTHETIC_TEST"),
        allowed_channel="SCRIPT",
        actor_id="designer",
    )
    old = p.context()
    writer = EngineeringReviewSession.open(root)
    option = writer.options()[-1]
    candidate = writer.scenario(option).candidate_objects[0].candidate_id
    writer.apply_decision(
        writer.preview_decision(
            option, candidate, "REJECT", actor="human", reason="checked"
        )
    )
    result = p.request(request(p, "selection.inspect", context=old))
    assert result.error.code == "REVISION_CONFLICT"


def test_workspace_same_candidate_id_in_two_options_is_scoped(tmp_path, eja02_design):
    root = _workspace(tmp_path, eja02_design)
    snapshot = api()(
        root,
        IdentityBindings(UUID(int=123), "workspace-dataset"),
        sample_kind="SYNTHETIC_TEST",
    )
    groups = {}
    for row in snapshot.package.objects:
        native = row.properties.get("legacy_candidate_id")
        if native:
            groups.setdefault(native, []).append(row)
    duplicates = [rows for rows in groups.values() if len(rows) > 1]
    assert duplicates
    for rows in duplicates:
        assert len({x.fw_uuid for x in rows}) == len(rows)
        assert len({x.properties["option_key"] for x in rows}) == len(rows)
    # Existing project candidates have unknown length metrics. Never fake zeros.
    assert snapshot.candidates is None


def test_workspace_source_records_bind_actual_payload_bytes(tmp_path, eja02_design):
    import json

    root = _workspace(tmp_path, eja02_design)
    bindings = IdentityBindings(UUID(int=123), "workspace-dataset")
    snapshot = api()(root, bindings, sample_kind="SYNTHETIC_TEST")
    manifest = json.loads(
        (root / "workspace_manifest.json").read_text(encoding="utf-8")
    )
    for source in snapshot.package.manifest.sources:
        identity = bindings.lookup(source.source_uuid)
        if identity.native_id == "workspace-public-facts":
            assert source.captured_at == "NOT_RECORDED"
            assert source.object_count == sum(
                x.state in {"FACT", "UNKNOWN"} for x in snapshot.package.objects
            )
        if identity.native_id == "workspace-option":
            option = next(
                x for x in manifest["options"] if x["option_key"] == identity.scope
            )
            payload = root / option["paths"]["candidate_package"]
            assert source.sha256 == hashlib.sha256(payload.read_bytes()).hexdigest()


@pytest.mark.parametrize("unresolved_endpoint", [False, True])
def test_relation_blockers_evidence_and_unknown_attributes_survive_projection(
    tmp_path, eja02_design, unresolved_endpoint
):
    from dataclasses import replace

    from cad2gis.design.engineering_workspace import write_engineering_workspace
    from cad2gis.design.models import (
        CandidateRelation,
        ConstraintResult,
        ConstraintStatus,
        Scenario,
    )
    from tests.design.test_candidate_evidence import NOW
    from tests.design.test_engineering_workspace_review import _review_ready_options
    from tests.design.workspace_source_fixture import create_bound_public_source

    result, options = eja02_design
    prepared = []
    for artifact in _review_ready_options(options):
        scenario = Scenario.from_record(artifact.scenario.to_record())
        ids = [x.candidate_id for x in scenario.candidate_objects]
        scenario.candidate_relations = [
            CandidateRelation(
                scenario_id=scenario.scenario_id,
                candidate_id="REL-G1-BLOCKED",
                candidate_kind="DESIGN_CANDIDATE",
                relation_type="SERVICE",
                source_object_id=ids[0],
                target_object_id="PUBLIC:UNMAPPED" if unresolved_endpoint else ids[1],
                source_objects=["PUBLIC:REL-EVIDENCE"],
                generation_rule="REL-RULE",
                design_reason="Relation constraint test",
                input_version=scenario.input_version,
                rule_version=scenario.rule_version,
                confidence=0.8,
                constraint_results=[
                    ConstraintResult(
                        rule_id="REL-CAPACITY-FAIL",
                        status=ConstraintStatus.FAIL,
                        hard_constraint=True,
                        message="Resource capacity exceeded.",
                        details={"required": 2},
                    )
                ],
                attributes={"future_relation_field": "preserve-me"},
                extensions={"vendor": "extension"},
            )
        ]
        prepared.append(replace(artifact, scenario=scenario))
    result, source = create_bound_public_source(result, tmp_path / "source.gpkg")
    root = write_engineering_workspace(
        result,
        tuple(prepared),
        source,
        tmp_path / "workspace",
        output_crs="EPSG:4326",
        generated_at=NOW,
    ).path
    snapshot = api()(
        root,
        IdentityBindings(UUID(int=123), "workspace-dataset"),
        sample_kind="SYNTHETIC_TEST",
    )
    blockers = [x for x in snapshot.package.issues if x.rule_id == "REL-CAPACITY-FAIL"]
    assert len(blockers) == len(prepared)
    assert all(x.blocks_publication and x.evidence_uuids for x in blockers)
    assert snapshot.design_validation.status == "FAIL"
    assert snapshot.design_validation.blocking_count >= len(prepared)
    assert all(x.legacy_details == {"required": 2} for x in blockers)
    if unresolved_endpoint:
        records = [
            x.properties["legacy_proposal"]
            for x in snapshot.package.objects
            if x.object_type == "RELATION_CANDIDATE"
        ]
    else:
        records = [x.legacy_proposal for x in snapshot.package.topology]
    assert len(records) == len(prepared)
    assert all(
        x["attributes"]["future_relation_field"] == "preserve-me" for x in records
    )
    assert all(x["extensions"] == {"vendor": "extension"} for x in records)


@pytest.mark.parametrize("source_crs", [None, "EPSG:3857"])
def test_source_geometry_cannot_be_relabelled_with_workspace_output_crs(
    tmp_path, eja02_design, source_crs
):
    import geopandas as gpd
    from cad2gis.commands.real import SnapshotError
    from cad2gis.design.engineering_workspace import write_engineering_workspace
    from shapely.geometry import Point
    from tests.design.test_candidate_evidence import NOW
    from tests.design.workspace_source_fixture import bind_public_source

    result, options = eja02_design
    source = tmp_path / "source.gpkg"
    frame = gpd.GeoDataFrame(
        {"CODE": ["IMB-FIXTURE"], "BPE_CODE": [None]},
        geometry=[Point(100000, 200000)],
        crs=source_crs,
    )
    frame.to_file(source, layer="IMB", driver="GPKG")
    result = bind_public_source(result, source)
    root = write_engineering_workspace(
        result,
        options,
        source,
        tmp_path / "workspace",
        output_crs="EPSG:4326",
        generated_at=NOW,
    ).path
    with pytest.raises(SnapshotError) as exc:
        api()(
            root,
            IdentityBindings(UUID(int=123), "workspace-dataset"),
            sample_kind="SYNTHETIC_TEST",
        )
    assert exc.value.error.code == "CRS_REQUIRED"

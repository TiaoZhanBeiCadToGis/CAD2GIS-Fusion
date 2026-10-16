import pytest

from cad2gis.commands.adapters.working_state import WorkingState, overlay
from cad2gis.commands.real import ReadSnapshot
from cad2gis.scene.models import EngineeringObject, IssueRecord
from tests.topology.test_assembly import package, uid


def test_overlay_preserves_imported_missing_evidence_and_blocking_summary():
    source = ReadSnapshot(package=package())
    state = WorkingState(
        objects=[
            EngineeringObject(fw_uuid=uid(901), object_type="IMB", state="DERIVED")
        ],
        issues=[
            IssueRecord(
                fw_uuid=uid(902),
                rule_id="CONVERSION_CONFLICT",
                severity="BLOCKER",
                object_uuids=[uid(901)],
                blocks_publication=True,
                message_key="conversion.conflict",
            )
        ],
        imports={"synthetic-artifact": {"missing_items": ["SOURCE_SEMANTICS_UNKNOWN"]}},
    )
    result = overlay(source, state)
    assert result.project_validation.status == "FAIL"
    assert result.project_validation.blocking_count == 1
    assert uid(902) in result.project_validation.issue_uuids
    assert "SOURCE_SEMANTICS_UNKNOWN" in result.package.manifest.missing_items
    assert "SOURCE_SEMANTICS_UNKNOWN" in result.design_missing_items
    assert not source.package.issues


def test_overlay_refuses_uuid_collision_between_source_and_object_identity():
    source = ReadSnapshot(package=package())
    state = WorkingState(
        objects=[
            EngineeringObject(
                fw_uuid=source.package.manifest.sources[0].source_uuid,
                object_type="IMB",
                state="DERIVED",
            )
        ]
    )
    import pytest

    from cad2gis.scene.service import SceneError

    with pytest.raises(SceneError, match="VERSION_CONFLICT"):
        overlay(source, state)


def test_overlay_exposes_durable_cad_audit_without_upgrading_confirmation():
    source = ReadSnapshot(package=package())
    state = WorkingState(
        imports={
            "artifact": {
                "missing_items": ["MAPPING_UNKNOWN"],
                "cad_audit": {
                    "audit_status": "UNVERIFIABLE",
                    "losses": ["TABLE_PROJECTION_SCOPE"],
                    "physical_partition_confirmed": False,
                },
            }
        }
    )
    result = overlay(source, state)
    assert result.cad_audit is not None
    assert result.cad_audit.audit_status == "UNVERIFIABLE"
    assert not result.cad_audit.physical_partition_confirmed
    assert "TABLE_PROJECTION_SCOPE" in result.cad_audit.losses


def test_recompute_accepts_removed_dirty_object_as_an_impact_seed():
    from uuid import uuid4

    from cad2gis.commands.adapters.working_operations import plan_recompute
    from cad2gis.commands.v1_6 import CommandRequestV1_6
    from cad2gis.topology.assembly import AssemblyRules
    from cad2gis.topology.issue_models import NetworkIssueRules
    from cad2gis.topology.preview import NetworkPolicy

    snapshot = ReadSnapshot(package=package())
    target = str(uid(901))
    state = WorkingState(dirty_uuids=[target])
    params = {
        "policy_ref": "test",
        "changed_object_uuids": [target],
        "reason": "recompute after removing a working object",
    }
    request = CommandRequestV1_6(
        request_id=uuid4(),
        command_id="design.recompute_affected",
        actor_id="designer",
        channel="SCRIPT",
        context=snapshot.context(),
        parameters=params,
    )
    policy = NetworkPolicy(
        policy_ref="test",
        assembly_rules=AssemblyRules(
            version="test", connection_types=["CABLE_ENDPOINT"]
        ),
        issue_rules=NetworkIssueRules(
            version="test", provenance_ref="SYNTHETIC", confirmed=False
        ),
    )
    result = plan_recompute(request, snapshot, params, state, policy)
    assert target in result.recomputation["affected_object_uuids"]
    assert not result.dirty_uuids


@pytest.mark.parametrize("dirty_seed", [4, 901])
def test_recompute_stage_plan_includes_outstanding_dirty_seeds(dirty_seed):
    from uuid import uuid4

    from cad2gis.commands.adapters.working_operations import plan_recompute
    from cad2gis.commands.v1_6 import CommandRequestV1_6
    from cad2gis.topology.assembly import AssemblyRules
    from cad2gis.topology.issue_models import NetworkIssueRules
    from cad2gis.topology.preview import NetworkPolicy

    snapshot = ReadSnapshot(package=package())
    state = WorkingState(dirty_uuids=[str(uid(dirty_seed))])
    params = {
        "policy_ref": "test",
        "changed_object_uuids": [str(uid(3))],
        "reason": "cable request also evaluates earlier dirty building or removed object",
    }
    request = CommandRequestV1_6(
        request_id=uuid4(),
        command_id="design.recompute_affected",
        actor_id="designer",
        channel="SCRIPT",
        context=snapshot.context(),
        parameters=params,
    )
    policy = NetworkPolicy(
        policy_ref="test",
        assembly_rules=AssemblyRules(
            version="test", connection_types=["CABLE_ENDPOINT"]
        ),
        issue_rules=NetworkIssueRules(
            version="test", provenance_ref="SYNTHETIC", confirmed=False
        ),
    )
    result = plan_recompute(request, snapshot, params, state, policy)
    stages = result.recomputation["stage_dependency_plan"]["invalidated_stages"]
    assert "DEMAND_NORMALIZATION" in stages
    assert "SERVICE_DOMAIN" in stages
    assert "PBO_PLANNING" in stages
    if dirty_seed == 901:
        assert "INPUT_AUDIT" in stages
    assert not result.dirty_uuids

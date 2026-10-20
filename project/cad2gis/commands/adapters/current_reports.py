"""A report is current only for its evaluated copy, facts, policy and producer."""

from cad2gis.scene.models import fingerprint

from .working_operations import evaluation_basis


def report_status(state, package, engine_digest, policies):
    selected = state.stage_reviews.get("installed_generation")
    if not selected:
        return "NOT_REQUESTED"
    report = state.recomputation
    if state.dirty_uuids or not report:
        return "REQUIRED"
    policy = policies.get(report.get("policy_ref"))
    current = (
        report.get("current_generation_execution_id")
        == selected["generation_execution_id"]
        and report.get("input_basis") == evaluation_basis(package)
        and report.get("engine_digest") == engine_digest
        and policy is not None
        and report.get("policy_digest") == fingerprint(policy.canonical_record())
    )
    return "CURRENT" if current else "REQUIRED"

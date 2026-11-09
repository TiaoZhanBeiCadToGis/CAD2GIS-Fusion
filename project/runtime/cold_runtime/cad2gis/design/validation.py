"""Read-only candidate package checks, not certification of engineering facts.

``ok`` describes package consistency. ``all_candidates_acceptable`` is a stricter
technical preflight; neither substitutes for ReviewService or human approval.
Absent fact, history and QGIS inputs are explicitly NOT_CHECKED.
"""
from collections import Counter

from pyproj.exceptions import ProjError
from shapely.errors import ShapelyError

from .models import CandidateObject, DesignStatus
from .review import ReviewService
from .scoring import BLOCKING_HARD_STATUSES
from .writers import load_candidate_package


GEOMETRY_TYPES = {
    "SITE": {"Point"}, "BOITE": {"Point"}, "PTECH": {"Point"}, "IMB": {"Point"},
    "CABLE": {"LineString", "MultiLineString"},
    "INFRASTRUCTURE": {"LineString", "MultiLineString"},
    "ZPM": {"Polygon", "MultiPolygon"}, "ZNRO": {"Polygon", "MultiPolygon"},
}


def _issue(code, message, scenario_id=None, candidate_id=None):
    return {"code": code, "message": message, "scenario_id": scenario_id, "candidate_id": candidate_id}


def _constraint_blockers(candidate, alternatives):
    blockers = []
    if not candidate.constraint_results:
        blockers.append("MISSING_CONSTRAINTS")
    for constraint in candidate.constraint_results:
        if constraint.details.get("review_invalidation"):
            blockers.append(f"INVALIDATED_CONSTRAINT:{constraint.rule_id}")
        if constraint.hard_constraint and constraint.status in BLOCKING_HARD_STATUSES:
            blockers.append(f"HARD_CONSTRAINT:{constraint.rule_id}:{constraint.status.value}")
    if alternatives:
        blockers.append("AMBIGUOUS_ALTERNATIVES")
    return blockers


def _geometry_checks(candidate, add_error, add_warning):
    allowed = GEOMETRY_TYPES.get(candidate.feature_type)
    if allowed is None:
        add_error("UNKNOWN_FEATURE_TYPE", f"Unsupported business feature type: {candidate.feature_type}")
    # An original footprint may legitimately differ from a corrected point.
    # Check proposed geometry when present, otherwise the preview fallback.
    geometry = candidate.proposed_geometry
    if geometry is None:
        geometry = candidate.original_geometry
    if geometry is None or geometry.is_empty:
        add_warning("MISSING_GEOMETRY", "Candidate has no nonempty preview geometry.")
        return ["MISSING_GEOMETRY"]
    if allowed is not None and geometry.geom_type not in allowed:
        add_error("GEOMETRY_TYPE_MISMATCH", f"{candidate.feature_type} cannot use {geometry.geom_type}.")
    if not geometry.is_valid:
        add_error("INVALID_GEOMETRY", "Candidate preview geometry is invalid.")
    return []


def _scenario_checks(scenario, package, report):
    candidates = [*scenario.candidate_objects, *scenario.candidate_relations]
    candidate_ids = {c.candidate_id for c in candidates}
    object_ids = {c.candidate_id for c in scenario.candidate_objects}
    sid = scenario.scenario_id
    alternatives = package.alternatives.get(sid, {})
    records = []
    score_blockers = []
    for candidate in candidates:
        cid = candidate.candidate_id
        start_errors = len(report["errors"])

        def add_error(code, message):
            report["errors"].append(_issue(code, message, sid, cid))

        def add_warning(code, message):
            report["warnings"].append(_issue(code, message, sid, cid))

        blockers = _constraint_blockers(candidate, alternatives.get(cid))
        approval_contradictions = list(blockers)
        score_blockers.extend(b for b in blockers if b.startswith(("HARD_CONSTRAINT:", "INVALIDATED_CONSTRAINT:")))
        for constraint in candidate.constraint_results:
            unknown = set(constraint.candidate_ids) - candidate_ids
            if unknown:
                add_error("UNKNOWN_CONSTRAINT_CANDIDATE", f"{constraint.rule_id}: {sorted(unknown)}")
        external_ids = []
        if isinstance(candidate, CandidateObject):
            blockers.extend(_geometry_checks(candidate, add_error, add_warning))
        else:
            references = {candidate.source_object_id, candidate.target_object_id}
            if candidate.source_object_id == candidate.target_object_id:
                add_error("RELATION_SELF_LOOP", "Relation endpoints must be distinct.")
            if references & (candidate_ids - object_ids):
                add_error("RELATION_ENDPOINT_IS_RELATION", "Relation endpoints must identify objects.")
            external_ids = sorted(references - candidate_ids)
            if external_ids:
                blockers.append("EXTERNAL_REFERENCES_NOT_CHECKED")
                add_warning("EXTERNAL_REFERENCES_NOT_CHECKED", f"No fact identity registry supplied: {external_ids}")

        if candidate.design_status is DesignStatus.PUBLISHED:
            add_error("UNSUPPORTED_PUBLICATION", "PUBLISHED candidate conflicts with NOT_PUBLISHED package.")
        if candidate.design_status is DesignStatus.APPROVED and approval_contradictions:
            add_error("APPROVAL_CONTRADICTION", f"APPROVED candidate has contradictory constraint evidence: {approval_contradictions}")
        if candidate.design_status in {DesignStatus.APPROVED, DesignStatus.REJECTED, DesignStatus.PUBLISHED}:
            blockers.append(f"TERMINAL_STATE:{candidate.design_status.value}")
        if len(report["errors"]) > start_errors:
            blockers.append("INVALID_CANDIDATE")
        records.append({"candidate_id": cid, "design_status": candidate.design_status.value,
                        "acceptance_blockers": list(dict.fromkeys(blockers)),
                        "external_object_ids": external_ids})

    score = package.scores.get(sid)
    if score is None:
        report["warnings"].append(_issue("MISSING_SCORE", "No score supplied; none was inferred.", sid))
    else:
        contradictions = []
        if score.eligible and score_blockers:
            contradictions.append("eligible score conflicts with blocking or invalidated constraints")
        if score.eligible and score.ineligible_reasons:
            contradictions.append("eligible score has ineligible reasons")
        if score.total_score is not None and (
            not score.components or any(value is None for value in score.components.values())
        ):
            contradictions.append("total score requires nonempty, complete components")
        if contradictions:
            report["errors"].append(_issue("SCORE_CONTRADICTION", "; ".join(contradictions), sid))
    return {"scenario_id": sid, "input_version": scenario.input_version,
            "rule_version": scenario.rule_version, "input_manifest_ref": scenario.input_manifest_ref,
            "spatial_status": scenario.spatial_status.value, "mode": scenario.mode.value,
            "score": None if score is None else score.to_record(), "candidates": records}


def validate_design_delivery(directory):
    """Return a JSON-safe consistency report without modifying any input file."""
    report = {
        "schema_version": "1.0", "scope": "CANDIDATE_PACKAGE", "ok": False,
        "all_candidates_acceptable": False, "sample_kind": None, "publication_status": None,
        "counts": {"scenarios": 0, "objects": 0, "relations": 0, "candidates": 0},
        "status_counts": {}, "scenarios": [], "errors": [], "warnings": [],
        "external_checks": {name: "NOT_CHECKED" for name in (
            "source_facts", "external_references", "fdt_ports", "qgis_project", "review_history", "publication_diff")},
        "limitations": [
            "Candidate declarations and constraint results are not independent source verification.",
            "No engineering rules, score weights, approval journal or publication transaction were supplied.",
            "Technical acceptance preflight neither applies a decision nor confirms GIS accuracy.",
        ],
    }
    try:
        package = load_candidate_package(directory)
        # Also validate the review consumer's stricter alternative-group contract.
        ReviewService(package.scenarios, alternatives=package.alternatives)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError, RecursionError, ProjError, ShapelyError) as exc:
        report["errors"].append(_issue("INVALID_PACKAGE", f"{type(exc).__name__}: {exc}"))
        return report
    report.update(sample_kind=package.sample_kind, publication_status=package.manifest["publication_status"])
    report["counts"]["scenarios"] = len(package.scenarios)
    statuses = Counter()
    for scenario in package.scenarios:
        report["counts"]["objects"] += len(scenario.candidate_objects)
        report["counts"]["relations"] += len(scenario.candidate_relations)
        statuses.update(c.design_status.value for c in [*scenario.candidate_objects, *scenario.candidate_relations])
        report["scenarios"].append(_scenario_checks(scenario, package, report))
    report["counts"]["candidates"] = report["counts"]["objects"] + report["counts"]["relations"]
    report["status_counts"] = dict(sorted(statuses.items()))
    if not report["counts"]["candidates"]:
        report["warnings"].append(_issue("EMPTY_PACKAGE", "No candidates were supplied."))
    report["ok"] = not report["errors"]
    report["all_candidates_acceptable"] = bool(report["ok"] and report["counts"]["candidates"] and all(
        not candidate["acceptance_blockers"] for scenario in report["scenarios"] for candidate in scenario["candidates"]))
    return report


__all__ = ["validate_design_delivery"]

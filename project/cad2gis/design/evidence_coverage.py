"""Deterministic coverage analysis across evidence and engineering rules."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from .evidence_corpus import (
    EngineeringEvidenceCorpus,
    EvidenceDecisionStatus,
    EvidenceSourceRole,
)
from .rule_authority import (
    RuleAuthorityLevel,
    RuleExecutionContext,
    RuleExecutionMode,
    authority_is_allowed,
)
from .rule_registry import EngineeringRuleRegistry, RuleLifecycleStatus

_REQUIRED_FORMAL_DOMAINS = frozenset(
    {
        "equipment_capacity",
        "splitter_policy",
        "cable_structure",
        "reserve_policy",
        "rack_port_policy",
        "rooted_topology",
        "cost_model",
        "approval_constraints",
    }
)
_OBJECT_ASSIGNING_PREDICATES = frozenset(
    {"OBJECT_BOX_ASSIGNMENT", "CABLE_ENDPOINT", "SERVICE_PATH", "ZONE_MEMBERSHIP"}
)


@dataclass(frozen=True)
class EvidenceCoverageReport:
    corpus_digest: str
    registry_digest: str
    execution_mode: str
    active_rule_refs: tuple[str, ...]
    excluded_rule_refs: tuple[Mapping[str, str], ...]
    source_counts: Mapping[str, int]
    observation_counts_by_class: Mapping[str, int]
    conflict_ids: tuple[str, ...]
    covered_domains: tuple[str, ...]
    missing_domains: tuple[str, ...]
    hidden_truth_risks: tuple[str, ...]
    promotion_candidates: tuple[str, ...]
    unknowns: tuple[str, ...]
    formal_engineering_approved: bool
    construction_grade: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "corpus_digest": self.corpus_digest,
            "registry_digest": self.registry_digest,
            "execution_mode": self.execution_mode,
            "active_rule_refs": list(self.active_rule_refs),
            "excluded_rule_refs": [dict(item) for item in self.excluded_rule_refs],
            "source_counts": dict(self.source_counts),
            "observation_counts_by_class": dict(self.observation_counts_by_class),
            "conflict_ids": list(self.conflict_ids),
            "covered_domains": list(self.covered_domains),
            "missing_domains": list(self.missing_domains),
            "hidden_truth_risks": list(self.hidden_truth_risks),
            "promotion_candidates": list(self.promotion_candidates),
            "unknowns": list(self.unknowns),
            "formal_engineering_approved": self.formal_engineering_approved,
            "construction_grade": self.construction_grade,
        }


def _rule_ref(rule) -> str:
    return f"{rule.rule_id}@{rule.rule_version}"


def analyze_evidence_coverage(
    corpus: EngineeringEvidenceCorpus,
    registry: EngineeringRuleRegistry,
    execution_context: RuleExecutionContext,
) -> EvidenceCoverageReport:
    if not isinstance(corpus, EngineeringEvidenceCorpus):
        raise TypeError("corpus must be an EngineeringEvidenceCorpus")
    if not isinstance(registry, EngineeringRuleRegistry):
        raise TypeError("registry must be an EngineeringRuleRegistry")
    if not isinstance(execution_context, RuleExecutionContext):
        raise TypeError("execution_context must be a RuleExecutionContext")

    active = registry.active_rules(execution_context=execution_context)
    active_refs = tuple(sorted(_rule_ref(rule) for rule in active))
    active_keys = {(rule.rule_id, rule.rule_version) for rule in active}
    excluded = []
    for rule in registry.rules:
        if (rule.rule_id, rule.rule_version) in active_keys:
            continue
        reason = (
            "LIFECYCLE"
            if rule.lifecycle_status is not RuleLifecycleStatus.ACTIVE
            else "AUTHORITY"
            if not authority_is_allowed(rule.authority_level, execution_context)
            else "SCOPE_OR_FILTER"
        )
        excluded.append(
            MappingProxyType({"rule_ref": _rule_ref(rule), "reason": reason})
        )

    source_counts: dict[str, int] = {}
    for source in corpus.sources:
        for role in source.content_roles:
            source_counts[role.value] = source_counts.get(role.value, 0) + 1
    observation_counts: dict[str, int] = {}
    for observation in corpus.observations:
        key = observation.evidence_class.value
        observation_counts[key] = observation_counts.get(key, 0) + 1

    supporting_source_ids = {
        source.source_id
        for source in registry.source_catalog
        if source.sha256 is not None and source.sha256.upper() == corpus.digest
    }
    covered = {
        rule.domain
        for rule in active
        if set(rule.source_refs) & supporting_source_ids
    }
    missing = _REQUIRED_FORMAL_DOMAINS - covered

    source_by_id = {source.source_id: source for source in corpus.sources}
    hidden_risks = tuple(
        sorted(
            observation.observation_id
            for observation in corpus.observations
            if EvidenceSourceRole.HIDDEN_TRUTH
            in source_by_id[observation.source_id].content_roles
            and (
                observation.predicate in _OBJECT_ASSIGNING_PREDICATES
                or observation.evidence_class.value == "HIDDEN_TRUTH"
            )
        )
    )
    promoted_sources = {
        record.source_rule_ref for record in registry.promotion_records
    }
    promotion_candidates = tuple(
        sorted(
            _rule_ref(rule)
            for rule in active
            if rule.authority_level is RuleAuthorityLevel.RESEARCH_VALIDATED
            and _rule_ref(rule).upper() not in promoted_sources
        )
    )
    unknowns = {
        observation.observation_id
        for observation in corpus.observations
        if observation.decision_status
        in {EvidenceDecisionStatus.CANDIDATE, EvidenceDecisionStatus.UNRESOLVED}
    }
    unknowns.update(
        conflict.conflict_id
        for conflict in corpus.conflicts
        if conflict.decision_status is EvidenceDecisionStatus.UNRESOLVED
    )
    formal_approved = (
        execution_context.mode is RuleExecutionMode.FORMAL
        and not missing
        and all(
            rule.authority_level is RuleAuthorityLevel.FORMAL_ENGINEERING
            for rule in active
        )
    )
    return EvidenceCoverageReport(
        corpus_digest=corpus.digest,
        registry_digest=registry.digest,
        execution_mode=execution_context.mode.value,
        active_rule_refs=active_refs,
        excluded_rule_refs=tuple(
            sorted(excluded, key=lambda item: (item["rule_ref"], item["reason"]))
        ),
        source_counts=MappingProxyType(dict(sorted(source_counts.items()))),
        observation_counts_by_class=MappingProxyType(
            dict(sorted(observation_counts.items()))
        ),
        conflict_ids=tuple(sorted(item.conflict_id for item in corpus.conflicts)),
        covered_domains=tuple(sorted(covered)),
        missing_domains=tuple(sorted(missing)),
        hidden_truth_risks=hidden_risks,
        promotion_candidates=promotion_candidates,
        unknowns=tuple(sorted(unknowns)),
        formal_engineering_approved=formal_approved,
        construction_grade=formal_approved,
    )


__all__ = ["EvidenceCoverageReport", "analyze_evidence_coverage"]

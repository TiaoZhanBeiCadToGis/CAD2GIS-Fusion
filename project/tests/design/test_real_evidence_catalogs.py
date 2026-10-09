from __future__ import annotations

from pathlib import Path

from cad2gis.design.evidence_corpus import (
    EvidenceDecisionStatus,
    EvidenceSourceRole,
    load_engineering_evidence_corpus,
)

CONFIG_ROOT = Path(__file__).parents[2] / "config" / "engineering_evidence"


def _load(name: str):
    return load_engineering_evidence_corpus(CONFIG_ROOT / name)


def test_repository_evidence_catalogs_load_with_portable_logical_references():
    catalogs = [
        _load("morocco_templates.yaml"),
        _load("task3_spec.yaml"),
        _load("pushpk_dreieich.yaml"),
    ]

    assert all(len(corpus.digest) == 64 for corpus in catalogs)
    assert all(
        ":\\" not in source.logical_reference
        and not source.logical_reference.startswith(("/", "\\\\"))
        for corpus in catalogs
        for source in corpus.sources
    )
    assert all(source.scope_ref for corpus in catalogs for source in corpus.sources)
    assert all(source.content_roles for corpus in catalogs for source in corpus.sources)


def test_morocco_design_relations_remain_hidden_or_unresolved():
    corpus = _load("morocco_templates.yaml")

    assert all(
        source.content_roles == (EvidenceSourceRole.HIDDEN_TRUTH,)
        for source in corpus.sources
    )
    assigning = {
        item.predicate: item.decision_status
        for item in corpus.observations
        if item.predicate in {"OBJECT_BOX_ASSIGNMENT", "CABLE_ENDPOINT", "SERVICE_PATH", "ZONE_MEMBERSHIP"}
    }
    assert assigning == {"CABLE_ENDPOINT": EvidenceDecisionStatus.UNRESOLVED}


def test_task3_operator_policy_is_reference_evidence_not_morocco_runtime_input():
    corpus = _load("task3_spec.yaml")
    operator_policy = corpus.observation("TASK3-OPERATOR-SPLIT-POLICY")

    assert corpus.sources[0].scope_ref == "TELEKOM_DREIEICH"
    assert EvidenceSourceRole.PRODUCT_REFERENCE in corpus.sources[0].content_roles
    assert operator_policy.decision_status is EvidenceDecisionStatus.CANDIDATE
    assert operator_policy.value == "REFERENCE_ONLY"


def test_pushpk_catalog_separates_native_candidates_and_foreign_utility_constraints():
    corpus = _load("pushpk_dreieich.yaml")
    roles = {source.source_id: set(source.content_roles) for source in corpus.sources}

    assert EvidenceSourceRole.SURVEY_INPUT in roles["PUSHPK-ADDRESS"]
    assert EvidenceSourceRole.EXISTING_RESOURCE in roles["PUSHPK-PIPES"]
    assert roles["PUSHPK-FOREIGN-UTILITIES"] == {
        EvidenceSourceRole.CONSTRUCTION_EVIDENCE
    }
    assert corpus.observation("PUSHPK-FOREIGN-UTILITY-CONSTRAINT").value is True

from __future__ import annotations

from pathlib import Path

from cad2gis.design import (
    RuleExecutionContext,
    RuleExecutionMode,
    analyze_evidence_coverage,
    load_engineering_evidence_corpus,
    load_engineering_rule_registry,
)

PROJECT_ROOT = Path(__file__).parents[2]


def _morocco(project: str):
    corpus = load_engineering_evidence_corpus(
        PROJECT_ROOT / "config" / "engineering_evidence" / "morocco_templates.yaml"
    )
    context = RuleExecutionContext(
        mode=RuleExecutionMode.RESEARCH,
        profile_id="MOROCCO_OBSERVED",
        project_id=project,
    )
    registry = load_engineering_rule_registry(
        PROJECT_ROOT / "config" / "engineering_rules" / "base.yaml",
        PROJECT_ROOT
        / "config"
        / "engineering_rules"
        / "research"
        / "morocco_observed.yaml",
        execution_context=context,
    )
    return corpus, registry, context


def test_coverage_report_is_deterministic_and_declares_research_limitations():
    corpus, registry, context = _morocco("HCA02")

    first = analyze_evidence_coverage(corpus, registry, context)
    second = analyze_evidence_coverage(corpus, registry, context)

    assert first.to_dict() == second.to_dict()
    assert first.corpus_digest == corpus.digest
    assert first.registry_digest == registry.digest
    assert first.execution_mode == "RESEARCH"
    assert first.formal_engineering_approved is False
    assert first.construction_grade is False
    assert "MRC-HCA02-MIXED-ACCESS-001@1.0.0" in first.active_rule_refs
    assert "splitter_policy" in first.missing_domains
    assert first.promotion_candidates


def test_three_morocco_projects_have_distinct_research_coverage():
    expected = {
        "EJA02-MRJ02": {"eja02_topology", "eja02_box_capacity", "eja02_access_layers"},
        "HCA02": {"hca02_access_strategy", "hca02_box_capacity", "hca02_incremental_design"},
        "HCA03": {
            "hca03_attachment_pattern",
            "hca03_box_capacity",
            "hca03_incremental_design",
            "hca03_quality_review",
        },
    }

    for project, domains in expected.items():
        corpus, registry, context = _morocco(project)
        report = analyze_evidence_coverage(corpus, registry, context)
        assert domains <= set(report.covered_domains)
        assert "MRC-BPE-CODE-MASK-001@1.0.0" in report.active_rule_refs
        assert {"splitter_policy", "rack_port_policy", "cost_model"} <= set(
            report.missing_domains
        )


def test_formal_coverage_excludes_research_rules_instead_of_promoting_them():
    corpus, registry, _ = _morocco("HCA03")
    formal = RuleExecutionContext(
        profile_id="MOROCCO_OBSERVED",
        project_id="HCA03",
    )

    report = analyze_evidence_coverage(corpus, registry, formal)

    assert not any(ref.startswith("MRC-") for ref in report.active_rule_refs)
    assert any(
        item["rule_ref"].startswith("MRC-") and item["reason"] == "AUTHORITY"
        for item in report.excluded_rule_refs
    )

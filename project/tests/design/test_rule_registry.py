from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest
import yaml
from cad2gis.design.rule_authority import RuleExecutionContext, RuleExecutionMode
from cad2gis.design.rule_registry import (
    RuleAuthorityLevel,
    RuleEvidenceClass,
    RuleLifecycleStatus,
    RuleRegistryError,
    load_engineering_rule_registry,
)

VALID_SOURCE = {
    "source_id": "SPEC",
    "source_type": "DOCUMENT",
    "uri_or_path": "project/docs/spec.md",
    "locator": "section 1",
    "sha256": None,
    "authority": "PROJECT",
    "license_or_confidentiality": "INTERNAL",
}

VALID_RULE = {
    "rule_id": "TEST-RULE-001",
    "rule_version": "1.0.0",
    "title": "Test source fact",
    "domain": "test_domain",
    "evidence_class": "SOURCE_FACT",
    "lifecycle_status": "ACTIVE",
    "scope_type": "GLOBAL",
    "scope_ref": "*",
    "source_refs": ["SPEC"],
    "applies_to": ["IMB.NB_LOC_TOT"],
    "parameters": {"required": True},
    "dependencies": [],
    "derivation": None,
    "design_gates": ["DEMAND_AND_PARTITION"],
    "notes": None,
    "supersedes": None,
}


def _write_registry(
    tmp_path: Path,
    rules: list[dict] | None = None,
    *,
    sources: list[dict] | None = None,
    name: str = "registry.yaml",
    registry_id: str = "TEST-REGISTRY",
    registry_version: str = "1.0.0",
    base_registry_ref: str | None = None,
    schema_version: str = "1.0",
    promotion_records: list[dict] | None = None,
    sort_keys: bool = False,
) -> Path:
    path = tmp_path / name
    payload = {
        "schema_version": schema_version,
        "registry_id": registry_id,
        "registry_version": registry_version,
        "base_registry_ref": base_registry_ref,
        "source_catalog": [VALID_SOURCE] if sources is None else sources,
        "rules": [VALID_RULE] if rules is None else rules,
    }
    if promotion_records is not None:
        payload["promotion_records"] = promotion_records
    path.write_text(yaml.safe_dump(payload, sort_keys=sort_keys), encoding="utf-8")
    return path


def test_schema_1_0_rule_defaults_to_formal_authority(tmp_path):
    registry = load_engineering_rule_registry(_write_registry(tmp_path))

    assert registry.rules[0].authority_level is RuleAuthorityLevel.FORMAL_ENGINEERING


def test_schema_1_1_requires_explicit_rule_authority(tmp_path):
    with pytest.raises(RuleRegistryError) as caught:
        load_engineering_rule_registry(
            _write_registry(tmp_path, schema_version="1.1")
        )

    assert caught.value.code == "MISSING_AUTHORITY_LEVEL"


def test_schema_1_1_rejects_unknown_rule_authority(tmp_path):
    rule = deepcopy(VALID_RULE)
    rule["authority_level"] = "UNVERIFIED"

    with pytest.raises(RuleRegistryError) as caught:
        load_engineering_rule_registry(
            _write_registry(tmp_path, [rule], schema_version="1.1")
        )

    assert caught.value.code == "INVALID_AUTHORITY_LEVEL"


def test_rule_authority_participates_in_registry_digest(tmp_path):
    formal = deepcopy(VALID_RULE)
    formal["authority_level"] = "FORMAL_ENGINEERING"
    research = deepcopy(VALID_RULE)
    research["authority_level"] = "RESEARCH_VALIDATED"

    formal_registry = load_engineering_rule_registry(
        _write_registry(
            tmp_path,
            [formal],
            name="formal.yaml",
            schema_version="1.1",
        )
    )
    research_registry = load_engineering_rule_registry(
        _write_registry(
            tmp_path,
            [research],
            name="research.yaml",
            schema_version="1.1",
        )
    )

    assert formal_registry.digest != research_registry.digest


def _authority_rule(rule_id: str, authority: str, **updates):
    rule = deepcopy(VALID_RULE)
    rule.update(
        {
            "rule_id": rule_id,
            "authority_level": authority,
            "parameters": {"required": True},
        }
    )
    rule.update(updates)
    return rule


def test_active_rules_filter_authority_by_explicit_execution_mode(tmp_path):
    rules = [
        _authority_rule("FORMAL", "FORMAL_ENGINEERING"),
        _authority_rule("RESEARCH", "RESEARCH_VALIDATED"),
        _authority_rule("REFERENCE", "REFERENCE_ONLY"),
        _authority_rule(
            "TEST",
            "TEST_ONLY",
            scope_type="SCENARIO",
            scope_ref="SC-1",
        ),
    ]
    path = _write_registry(tmp_path, rules, schema_version="1.1")

    formal = load_engineering_rule_registry(path)
    research_context = RuleExecutionContext(mode=RuleExecutionMode.RESEARCH)
    research = load_engineering_rule_registry(
        path,
        execution_context=research_context,
    )
    scenario_context = RuleExecutionContext(
        mode=RuleExecutionMode.SCENARIO,
        scenario_id="SC-1",
    )
    scenario = load_engineering_rule_registry(
        path,
        execution_context=scenario_context,
    )

    assert {rule.rule_id for rule in formal.active_rules()} == {"FORMAL"}
    assert {
        rule.rule_id
        for rule in research.active_rules(execution_context=research_context)
    } == {"FORMAL", "RESEARCH"}
    assert {
        rule.rule_id
        for rule in scenario.active_rules(execution_context=scenario_context)
    } == {"FORMAL", "RESEARCH", "TEST"}


def test_active_rules_compose_authority_domain_and_gate_filters(tmp_path):
    rules = [
        _authority_rule("FORMAL-MATCH", "FORMAL_ENGINEERING"),
        _authority_rule(
            "FORMAL-OTHER-DOMAIN",
            "FORMAL_ENGINEERING",
            domain="other_domain",
        ),
        _authority_rule(
            "FORMAL-OTHER-GATE",
            "FORMAL_ENGINEERING",
            design_gates=["FIBRE_DETAIL"],
        ),
        _authority_rule("RESEARCH-MATCH", "RESEARCH_VALIDATED"),
    ]
    context = RuleExecutionContext(mode=RuleExecutionMode.RESEARCH)
    registry = load_engineering_rule_registry(
        _write_registry(tmp_path, rules, schema_version="1.1"),
        execution_context=context,
    )

    selected = registry.active_rules(
        "test_domain",
        "DEMAND_AND_PARTITION",
        execution_context=context,
    )

    assert {rule.rule_id for rule in selected} == {"FORMAL-MATCH", "RESEARCH-MATCH"}


def test_loader_execution_context_supplies_scope_and_rejects_inconsistent_legacy_scope(
    tmp_path,
):
    rule = _authority_rule(
        "PROJECT-RULE",
        "RESEARCH_VALIDATED",
        scope_type="PROJECT",
        scope_ref="HCA02",
    )
    path = _write_registry(tmp_path, [rule], schema_version="1.1")
    context = RuleExecutionContext(
        mode=RuleExecutionMode.RESEARCH,
        project_id="HCA02",
    )

    registry = load_engineering_rule_registry(path, execution_context=context)
    assert [item.rule_id for item in registry.rules] == ["PROJECT-RULE"]

    same = load_engineering_rule_registry(
        path,
        scope_context={"project": "HCA02"},
        execution_context=context,
    )
    assert same.digest == registry.digest

    with pytest.raises(RuleRegistryError) as caught:
        load_engineering_rule_registry(
            path,
            scope_context={"PROJECT": "HCA03"},
            execution_context=context,
        )

    assert caught.value.code == "INVALID_EXECUTION_CONTEXT"


def _promoted_rule_pair():
    source = _authority_rule(
        "CAPACITY-RULE",
        "RESEARCH_VALIDATED",
        rule_version="1.0.0",
        lifecycle_status="SUPERSEDED",
    )
    target = _authority_rule(
        "CAPACITY-RULE",
        "FORMAL_ENGINEERING",
        rule_version="2.0.0",
        supersedes="CAPACITY-RULE@1.0.0",
    )
    return source, target


def _valid_promotion(**updates):
    promotion = {
        "promotion_id": "PROMOTE-CAPACITY-001",
        "source_rule_ref": "CAPACITY-RULE@1.0.0",
        "promoted_rule_ref": "CAPACITY-RULE@2.0.0",
        "decision": "APPROVED",
        "approved_by": "REVIEWER-7",
        "approved_role": "CHIEF DESIGNER",
        "approved_at": "2026-09-29T10:30:00+08:00",
        "scope_type": "GLOBAL",
        "scope_ref": "*",
        "evidence_refs": ["SPEC"],
        "validation_refs": ["TEST:CAPACITY", "REPORT:TOPOLOGY"],
        "notes": "Validated promotion fixture.",
    }
    promotion.update(updates)
    return promotion


def test_schema_1_1_loads_valid_research_to_formal_promotion(tmp_path):
    source, target = _promoted_rule_pair()
    registry = load_engineering_rule_registry(
        _write_registry(
            tmp_path,
            [source, target],
            schema_version="1.1",
            promotion_records=[_valid_promotion()],
        )
    )

    assert [record.promotion_id for record in registry.promotion_records] == [
        "PROMOTE-CAPACITY-001"
    ]
    assert {rule.rule_version for rule in registry.active_rules()} == {"2.0.0"}


@pytest.mark.parametrize(
    ("rules_mutator", "promotion_mutator", "expected_code"),
    [
        (lambda source, target: [target], lambda item: item, "PROMOTION_SOURCE_MISSING"),
        (
            lambda source, target: [source, {**target, "supersedes": None}],
            lambda item: item,
            "INVALID_PROMOTION",
        ),
        (
            lambda source, target: [source, target],
            lambda item: {**item, "evidence_refs": ["MISSING"]},
            "PROMOTION_APPROVAL_MISSING",
        ),
        (
            lambda source, target: [source, target],
            lambda item: {**item, "promoted_rule_ref": "CAPACITY-RULE@1.0.0"},
            "INVALID_PROMOTION",
        ),
    ],
)
def test_registry_rejects_invalid_promotion_lineage(
    tmp_path,
    rules_mutator,
    promotion_mutator,
    expected_code,
):
    source, target = _promoted_rule_pair()

    with pytest.raises(RuleRegistryError) as caught:
        load_engineering_rule_registry(
            _write_registry(
                tmp_path,
                rules_mutator(source, target),
                schema_version="1.1",
                promotion_records=[promotion_mutator(_valid_promotion())],
            )
        )

    assert caught.value.code == expected_code


def test_formal_superseding_rule_requires_explicit_promotion_record(tmp_path):
    source, target = _promoted_rule_pair()

    with pytest.raises(RuleRegistryError) as caught:
        load_engineering_rule_registry(
            _write_registry(
                tmp_path,
                [source, target],
                schema_version="1.1",
                promotion_records=[],
            )
        )

    assert caught.value.code == "PROMOTION_APPROVAL_MISSING"


def test_duplicate_promotion_ids_are_rejected(tmp_path):
    source, target = _promoted_rule_pair()

    with pytest.raises(RuleRegistryError) as caught:
        load_engineering_rule_registry(
            _write_registry(
                tmp_path,
                [source, target],
                schema_version="1.1",
                promotion_records=[_valid_promotion(), _valid_promotion()],
            )
        )

    assert caught.value.code == "INVALID_PROMOTION"


def test_promotion_cannot_rename_rule_to_bypass_lineage(tmp_path):
    source, target = _promoted_rule_pair()
    target = {
        **target,
        "rule_id": "RENAMED-CAPACITY-RULE",
        "supersedes": "CAPACITY-RULE@1.0.0",
    }
    promotion = _valid_promotion(
        promoted_rule_ref="RENAMED-CAPACITY-RULE@2.0.0"
    )

    with pytest.raises(RuleRegistryError) as caught:
        load_engineering_rule_registry(
            _write_registry(
                tmp_path,
                [source, target],
                schema_version="1.1",
                promotion_records=[promotion],
            )
        )

    assert caught.value.code == "INVALID_PROMOTION"


def test_overlay_promotion_retains_research_source_as_history(tmp_path):
    source, target = _promoted_rule_pair()
    base = _write_registry(
        tmp_path,
        [source],
        name="base-promote.yaml",
        schema_version="1.1",
    )
    overlay = _write_registry(
        tmp_path,
        [target],
        sources=[],
        name="overlay-promote.yaml",
        registry_id="PROMOTED-OVERLAY",
        registry_version="2.0.0",
        base_registry_ref="TEST-REGISTRY@1.0.0",
        schema_version="1.1",
        promotion_records=[_valid_promotion()],
    )

    registry = load_engineering_rule_registry(base, overlay)

    assert {(rule.rule_version, rule.authority_level.value) for rule in registry.rules} == {
        ("1.0.0", "RESEARCH_VALIDATED"),
        ("2.0.0", "FORMAL_ENGINEERING"),
    }
    assert [rule.rule_version for rule in registry.active_rules()] == ["2.0.0"]


def test_loader_returns_immutable_validated_registry_with_stable_shape(tmp_path):
    registry = load_engineering_rule_registry(_write_registry(tmp_path))

    assert registry.registry_id == "TEST-REGISTRY"
    assert registry.rules[0].evidence_class is RuleEvidenceClass.SOURCE_FACT
    assert registry.rules[0].lifecycle_status is RuleLifecycleStatus.ACTIVE
    assert len(registry.digest) == 64
    assert registry.digest == registry.digest.upper()
    with pytest.raises(TypeError):
        registry.rules[0].parameters["required"] = False


def test_loader_rejects_duplicate_yaml_key(tmp_path):
    path = tmp_path / "duplicate.yaml"
    path.write_text(
        "schema_version: '1.0'\n"
        "schema_version: '1.0'\n"
        "registry_id: TEST\n"
        "registry_version: '1.0'\n"
        "base_registry_ref: null\n"
        "source_catalog: []\n"
        "rules: []\n",
        encoding="utf-8",
    )

    with pytest.raises(RuleRegistryError) as caught:
        load_engineering_rule_registry(path)

    assert caught.value.code == "DUPLICATE_YAML_KEY"


@pytest.mark.parametrize(
    ("mutate", "expected_code"),
    [
        (lambda rule: rule.update({"unknown_key": True}), "UNKNOWN_FIELD"),
        (lambda rule: rule.update({"source_refs": ["MISSING"]}), "MISSING_SOURCE_REFERENCE"),
        (
            lambda rule: rule.update(
                {"evidence_class": "PENDING_CONFIRM", "lifecycle_status": "ACTIVE"}
            ),
            "INVALID_EVIDENCE_STATUS_COMBINATION",
        ),
        (
            lambda rule: rule.update(
                {"evidence_class": "TEST_ASSUMPTION", "scope_type": "GLOBAL"}
            ),
            "INVALID_SCOPE",
        ),
        (
            lambda rule: rule.update(
                {"evidence_class": "HIDDEN_TRUTH", "design_gates": ["AUDIT_ONLY"]}
            ),
            "INVALID_EVIDENCE_STATUS_COMBINATION",
        ),
        (
            lambda rule: rule.update(
                {
                    "evidence_class": "DERIVED_RULE",
                    "dependencies": [],
                    "derivation": None,
                }
            ),
            "UNDECLARED_DEPENDENCY",
        ),
    ],
)
def test_loader_rejects_invalid_rule_contracts(tmp_path, mutate, expected_code):
    rule = deepcopy(VALID_RULE)
    mutate(rule)

    with pytest.raises(RuleRegistryError) as caught:
        load_engineering_rule_registry(_write_registry(tmp_path, [rule]))

    assert caught.value.code == expected_code


def test_loader_rejects_duplicate_rule_identity(tmp_path):
    duplicate = deepcopy(VALID_RULE)

    with pytest.raises(RuleRegistryError) as caught:
        load_engineering_rule_registry(_write_registry(tmp_path, [VALID_RULE, duplicate]))

    assert caught.value.code == "DUPLICATE_RULE_ID"


def test_registry_digest_and_rule_order_ignore_yaml_order(tmp_path):
    later = deepcopy(VALID_RULE)
    later.update({"rule_id": "ZZZ-RULE", "rule_version": "1.0.0"})
    first = load_engineering_rule_registry(
        _write_registry(tmp_path, [later, VALID_RULE], name="first.yaml", sort_keys=False)
    )
    second = load_engineering_rule_registry(
        _write_registry(tmp_path, [VALID_RULE, later], name="second.yaml", sort_keys=True)
    )

    assert [item.rule_id for item in first.rules] == ["TEST-RULE-001", "ZZZ-RULE"]
    assert first.digest == second.digest


def _overlay_rule(**updates):
    rule = deepcopy(VALID_RULE)
    rule.update(
        {
            "rule_version": "2.0.0",
            "scope_type": "PROJECT",
            "scope_ref": "PROJECT-1",
            "supersedes": "TEST-RULE-001@1.0.0",
        }
    )
    rule.update(updates)
    return rule


def test_project_overlay_explicitly_supersedes_base_rule(tmp_path):
    base = _write_registry(tmp_path, name="base.yaml")
    overlay = _write_registry(
        tmp_path,
        [_overlay_rule()],
        name="overlay.yaml",
        registry_id="PROJECT-OVERLAY",
        registry_version="2.0.0",
        base_registry_ref="TEST-REGISTRY@1.0.0",
    )

    registry = load_engineering_rule_registry(
        base, overlay, scope_context={"PROJECT": "PROJECT-1"}
    )

    assert [(item.rule_id, item.rule_version) for item in registry.rules] == [
        ("TEST-RULE-001", "2.0.0")
    ]
    assert registry.active_rules(domain="test_domain", gate="DEMAND_AND_PARTITION") == registry.rules


def test_overlay_rule_outside_scope_is_not_activated(tmp_path):
    base = _write_registry(tmp_path, name="base.yaml")
    overlay = _write_registry(
        tmp_path,
        [_overlay_rule(rule_id="PROJECT-ONLY", supersedes=None)],
        name="overlay.yaml",
        registry_id="PROJECT-OVERLAY",
        registry_version="2.0.0",
        base_registry_ref="TEST-REGISTRY@1.0.0",
    )

    registry = load_engineering_rule_registry(
        base, overlay, scope_context={"PROJECT": "PROJECT-OTHER"}
    )

    assert [item.rule_id for item in registry.rules] == ["TEST-RULE-001"]


def test_scoped_base_rule_is_filtered_when_overlay_is_present(tmp_path):
    scoped_base_rule = deepcopy(VALID_RULE)
    scoped_base_rule.update(
        {
            "scope_type": "PROJECT",
            "scope_ref": "PROJECT-OTHER",
        }
    )
    base = _write_registry(tmp_path, [scoped_base_rule], name="base.yaml")
    overlay = _write_registry(
        tmp_path,
        [],
        name="overlay.yaml",
        registry_id="PROJECT-OVERLAY",
        registry_version="2.0.0",
        base_registry_ref="TEST-REGISTRY@1.0.0",
    )

    registry = load_engineering_rule_registry(
        base, overlay, scope_context={"PROJECT": "PROJECT-1"}
    )

    assert registry.rules == ()


@pytest.mark.parametrize(
    "overlay_rule",
    [
        _overlay_rule(supersedes=None),
        _overlay_rule(parameters={"required": False}),
        _overlay_rule(
            rule_id="RENAMED-SAFETY-RULE",
            domain="safety_hidden_truth",
            parameters={"allow_hidden_truth": True},
            supersedes=None,
        ),
    ],
)
def test_overlay_cannot_implicitly_replace_or_relax_safety(tmp_path, overlay_rule):
    base_rule = deepcopy(VALID_RULE)
    if overlay_rule["domain"] == "safety_hidden_truth":
        base_rule.update(
            {
                "rule_id": "BASE-HIDDEN-SAFETY",
                "domain": "safety_hidden_truth",
                "parameters": {"allow_hidden_truth": False},
            }
        )
    base = _write_registry(tmp_path, [base_rule], name="base.yaml")
    overlay = _write_registry(
        tmp_path,
        [overlay_rule],
        name="overlay.yaml",
        registry_id="PROJECT-OVERLAY",
        registry_version="2.0.0",
        base_registry_ref="TEST-REGISTRY@1.0.0",
    )

    with pytest.raises(RuleRegistryError) as caught:
        load_engineering_rule_registry(base, overlay, scope_context={"PROJECT": "PROJECT-1"})

    assert caught.value.code == "UNSAFE_OVERRIDE"


def test_conflicting_active_rules_for_same_target_are_rejected(tmp_path):
    other = deepcopy(VALID_RULE)
    other.update({"rule_id": "TEST-RULE-002", "parameters": {"required": False}})

    with pytest.raises(RuleRegistryError) as caught:
        load_engineering_rule_registry(_write_registry(tmp_path, [VALID_RULE, other]))

    assert caught.value.code == "RULE_CONFLICT"


def test_active_formal_rule_cannot_use_only_absolute_local_source(tmp_path):
    absolute_source = deepcopy(VALID_SOURCE)
    absolute_source["uri_or_path"] = "C:/private/spec.pdf"

    with pytest.raises(RuleRegistryError) as caught:
        load_engineering_rule_registry(
            _write_registry(tmp_path, sources=[absolute_source])
        )

    assert caught.value.code == "MISSING_SOURCE_REFERENCE"


def test_repository_base_registry_loads_only_project_independent_safety_rules():
    path = Path(__file__).parents[2] / "config" / "engineering_rules" / "base.yaml"

    registry = load_engineering_rule_registry(path)

    assert registry.schema_version == "1.1"
    assert {rule.domain for rule in registry.active_rules()} == {
        "fibre_prerequisites",
        "safety_crs_confirmation",
        "safety_hidden_truth",
        "safety_test_assumption",
        "safety_unknown_capacity",
    }
    assert len(registry.digest) == 64
    assert all(rule.scope_type.value == "GLOBAL" for rule in registry.rules)
    assert all(
        rule.authority_level is RuleAuthorityLevel.FORMAL_ENGINEERING
        for rule in registry.rules
    )


def test_hca03_capacity_assumptions_are_scenario_scoped_test_only_rules():
    config = Path(__file__).parents[2] / "config" / "engineering_rules"
    context = RuleExecutionContext(
        mode=RuleExecutionMode.SCENARIO,
        profile_id="MOROCCO_OBSERVED",
        project_id="HCA03",
        scenario_id="hca03_mvp_v1",
    )
    registry = load_engineering_rule_registry(
        config / "base.yaml",
        config / "research" / "morocco_observed.yaml",
        execution_context=context,
    )
    expected = {
        "MRC-HCA03-BPE-PBO16-TEST-001",
        "MRC-HCA03-FIBRE-UNIT-TEST-001",
    }
    selected = {rule.rule_id: rule for rule in registry.active_rules(execution_context=context)}

    assert expected <= set(selected)
    assert all(selected[rule_id].evidence_class is RuleEvidenceClass.TEST_ASSUMPTION for rule_id in expected)
    assert all(selected[rule_id].authority_level is RuleAuthorityLevel.TEST_ONLY for rule_id in expected)
    assert all(selected[rule_id].scope_ref == "hca03_mvp_v1" for rule_id in expected)


def test_overlay_derived_rule_can_reference_base_rule_and_source(tmp_path):
    base = _write_registry(tmp_path, name="base.yaml")
    derived = deepcopy(VALID_RULE)
    derived.update(
        {
            "rule_id": "DERIVED-OVERLAY",
            "rule_version": "1.0.0",
            "evidence_class": "DERIVED_RULE",
            "scope_type": "PROJECT",
            "scope_ref": "PROJECT-1",
            "dependencies": ["TEST-RULE-001"],
            "derivation": "Deterministic projection from the base source fact.",
            "supersedes": None,
        }
    )
    overlay = _write_registry(
        tmp_path,
        [derived],
        sources=[],
        name="overlay.yaml",
        registry_id="PROJECT-OVERLAY",
        registry_version="1.0.0",
        base_registry_ref="TEST-REGISTRY@1.0.0",
    )

    registry = load_engineering_rule_registry(
        base, overlay, scope_context={"PROJECT": "PROJECT-1"}
    )

    assert {rule.rule_id for rule in registry.rules} == {
        "TEST-RULE-001",
        "DERIVED-OVERLAY",
    }


def test_registry_rejects_dependency_cycle(tmp_path):
    left = deepcopy(VALID_RULE)
    left.update(
        {
            "rule_id": "LEFT",
            "evidence_class": "DERIVED_RULE",
            "dependencies": ["RIGHT"],
            "derivation": "Uses RIGHT.",
        }
    )
    right = deepcopy(VALID_RULE)
    right.update(
        {
            "rule_id": "RIGHT",
            "evidence_class": "DERIVED_RULE",
            "dependencies": ["LEFT"],
            "derivation": "Uses LEFT.",
        }
    )

    with pytest.raises(RuleRegistryError) as caught:
        load_engineering_rule_registry(_write_registry(tmp_path, [left, right]))

    assert caught.value.code == "UNDECLARED_DEPENDENCY"

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import MappingProxyType

import geopandas as gpd
import pandas as pd
import pytest
import yaml
from cad2gis.design.input_package import (
    DesignInputManifest,
    DesignInputPackage,
    EvidenceIndex,
    FrozenInputFile,
    InputRelation,
)
from cad2gis.design.readiness import (
    DesignReadinessLevel,
    ReadinessCheckStatus,
    ReadinessEvaluationError,
    _highest_contiguous_gate,
    evaluate_design_readiness,
)
from cad2gis.design.rule_authority import RuleExecutionContext, RuleExecutionMode
from cad2gis.design.rule_registry import load_engineering_rule_registry
from shapely.geometry import LineString, Point

LAYERS = ("SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO")


def _frame(records, crs="EPSG:32631"):
    if records:
        return gpd.GeoDataFrame(records, geometry="geometry", crs=crs)
    return gpd.GeoDataFrame(
        pd.DataFrame({"CODE": pd.Series(dtype="object")}),
        geometry=gpd.GeoSeries([], crs=crs),
        crs=crs,
    )


def _package(
    *,
    site_rows=None,
    imb_rows=None,
    boite_rows=None,
    cable_rows=None,
    ptech_rows=None,
    infrastructure_rows=None,
    relations=(),
    file_roles=("GPKG",),
    output_crs="EPSG:32631",
    crs_status="SOURCE_CONFIRMED",
):
    rows = {
        "SITE": site_rows or [],
        "BOITE": boite_rows or [],
        "PTECH": ptech_rows or [],
        "IMB": imb_rows or [],
        "CABLE": cable_rows or [],
        "INFRASTRUCTURE": infrastructure_rows or [],
        "ZPM": [],
        "ZNRO": [],
    }
    layers = {name: _frame(rows[name], output_crs) for name in LAYERS}
    counts = {name: len(frame) for name, frame in layers.items()}
    files = tuple(
        FrozenInputFile(
            role=role,
            reference=f"{role.lower()}.dat",
            path=Path(f"{role.lower()}.dat"),
            sha256=(str(index + 1) * 64)[:64],
            size_bytes=index + 1,
        )
        for index, role in enumerate(file_roles)
    )
    manifest = DesignInputManifest(
        path=Path("design_input_manifest.json"),
        manifest_schema_version="1.0",
        freeze_status="GIS_APPROVED",
        conversion_run_id="readiness-test-v1",
        rule_version="conversion-v1",
        project_profile="synthetic-readiness",
        output_crs=output_crs,
        crs_status=crs_status,
        layer_counts=MappingProxyType(counts),
        absence_reasons=MappingProxyType(
            {name: "NOT_PRESENT_IN_SOURCE" for name, count in counts.items() if not count}
        ),
        evidence_package_ref=(),
        unresolved_items=(),
        files=files,
        raw=MappingProxyType(
            {
                "source_crs": output_crs,
                "output_crs": output_crs,
                "crs_status": crs_status,
            }
        ),
        extensions=MappingProxyType({}),
    )
    return DesignInputPackage(
        manifest=manifest,
        layers=MappingProxyType(layers),
        relations=tuple(relations),
        evidence_index=EvidenceIndex(
            by_role=MappingProxyType({role: (item,) for role, item in zip(file_roles, files)}),
            by_reference=MappingProxyType({item.reference: item for item in files}),
        ),
        issues=(),
    )


@pytest.fixture
def registry():
    path = Path(__file__).parents[2] / "config" / "engineering_rules" / "base.yaml"
    return load_engineering_rule_registry(path)


def test_trusted_package_without_demand_is_audit_only(registry):
    report = evaluate_design_readiness(_package(), registry)

    assert report.highest_safe_level is DesignReadinessLevel.AUDIT_ONLY
    assert report.gate_statuses["AUDIT_ONLY"] is ReadinessCheckStatus.PASS
    assert report.gate_statuses["DEMAND_AND_PARTITION"] is ReadinessCheckStatus.BLOCKED
    assert {item.check_id for item in report.checks} >= {
        "INPUT_PACKAGE_ACCEPTED",
        "IMB_DEMAND_UNKNOWN",
    }


def test_evaluator_rejects_forged_registry_digest(registry):
    forged = replace(registry, digest="A" * 64)

    with pytest.raises(ReadinessEvaluationError) as caught:
        evaluate_design_readiness(_package(), forged)

    assert caught.value.code == "INVALID_RULE_REGISTRY"


def _site(code="SITE-001", x=0.0):
    return {"CODE": code, "TYPE": "PM", "geometry": Point(x, 0.0)}


def _imb(*, res=8, pro=2, total=10, code="IMB-001"):
    return {
        "CODE": code,
        "NB_LOC_RES": res,
        "NB_LOC_PRO": pro,
        "NB_LOC_TOT": total,
        "geometry": Point(10.0, 0.0),
    }


def _registry_with_root_candidate(tmp_path):
    base = Path(__file__).parents[2] / "config" / "engineering_rules" / "base.yaml"
    overlay = tmp_path / "root-overlay.yaml"
    overlay.write_text(
        yaml.safe_dump(
            {
                "schema_version": "1.1",
                "registry_id": "READINESS-ROOT-OVERLAY",
                "registry_version": "1.0.0",
                "base_registry_ref": "FIBERWEAVE-ENGINEERING-BASE@2026-09-29",
                "source_catalog": [
                    {
                        "source_id": "TEST-SPEC",
                        "source_type": "DOCUMENT",
                        "uri_or_path": "project/tests/design/test_readiness.py",
                        "locator": "root candidate fixture",
                        "sha256": None,
                        "authority": "TEST",
                        "license_or_confidentiality": "INTERNAL",
                    }
                ],
                "rules": [
                    {
                        "rule_id": "ROOT-CANDIDATE-TEST",
                        "rule_version": "1.0.0",
                        "title": "Allow explicit root candidate selection",
                        "domain": "root_selection",
                        "evidence_class": "SOURCE_FACT",
                        "authority_level": "FORMAL_ENGINEERING",
                        "lifecycle_status": "ACTIVE",
                        "scope_type": "PROJECT",
                        "scope_ref": "synthetic-readiness",
                        "source_refs": ["TEST-SPEC"],
                        "applies_to": ["SITE.ROOT"],
                        "parameters": {"allow_candidate_selection": True},
                        "dependencies": [],
                        "derivation": None,
                        "design_gates": ["DEMAND_AND_PARTITION"],
                        "notes": None,
                        "supersedes": None,
                    }
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return load_engineering_rule_registry(
        base, overlay, scope_context={"PROJECT": "synthetic-readiness"}
    )


@pytest.mark.parametrize(
    ("res", "pro", "total", "expected_check", "should_pass"),
    [
        (8, 2, 10, None, True),
        (" 8 ", "2", "10", None, True),
        (8, 2, 11, "IMB_DEMAND_MISMATCH", False),
        (0, 0, -1, "IMB_DEMAND_NEGATIVE", False),
        (None, None, None, "IMB_DEMAND_UNKNOWN", False),
        (None, None, float("nan"), "IMB_DEMAND_UNKNOWN", False),
        (None, None, "", "IMB_DEMAND_UNKNOWN", False),
        (None, None, "NR", "IMB_DEMAND_UNKNOWN", False),
        (None, None, "UNKNOWN", "IMB_DEMAND_UNKNOWN", False),
        (None, None, 10, "IMB_DEMAND_BREAKDOWN_UNKNOWN", True),
        (8, 2, 10.5, "IMB_DEMAND_INVALID", False),
    ],
)
def test_demand_values_are_conservative_and_exact(
    registry, res, pro, total, expected_check, should_pass
):
    report = evaluate_design_readiness(
        _package(site_rows=[_site()], imb_rows=[_imb(res=res, pro=pro, total=total)]),
        registry,
    )
    check_ids = {item.check_id for item in report.checks}

    if expected_check is not None:
        assert expected_check in check_ids
    assert (
        report.gate_statuses["DEMAND_AND_PARTITION"] is ReadinessCheckStatus.PASS
    ) is should_pass


def test_unique_site_root_allows_demand_partition(registry):
    report = evaluate_design_readiness(
        _package(site_rows=[_site()], imb_rows=[_imb()]), registry
    )

    assert report.highest_safe_level is DesignReadinessLevel.DEMAND_AND_PARTITION
    assert report.gate_statuses["DEMAND_AND_PARTITION"] is ReadinessCheckStatus.PASS


def test_missing_root_is_blocking_without_candidate_rule(registry):
    report = evaluate_design_readiness(_package(imb_rows=[_imb()]), registry)

    assert "ROOT_SITE_MISSING" in {item.check_id for item in report.checks}
    assert report.highest_safe_level is DesignReadinessLevel.AUDIT_ONLY


def test_explicit_root_candidate_rule_allows_partition_with_warning(tmp_path):
    report = evaluate_design_readiness(
        _package(imb_rows=[_imb()]), _registry_with_root_candidate(tmp_path)
    )

    assert report.highest_safe_level is DesignReadinessLevel.DEMAND_AND_PARTITION
    warning = next(item for item in report.checks if item.check_id == "ROOT_SITE_CANDIDATE_REQUIRED")
    assert warning.status is ReadinessCheckStatus.WARNING


def test_multiple_unconstrained_roots_are_blocking(registry):
    report = evaluate_design_readiness(
        _package(site_rows=[_site("SITE-1", 0.0), _site("SITE-2", 100.0)], imb_rows=[_imb()]),
        registry,
    )

    assert "ROOT_SITE_AMBIGUOUS" in {item.check_id for item in report.checks}
    assert report.highest_safe_level is DesignReadinessLevel.AUDIT_ONLY


def test_nonempty_imb_bpe_code_blocks_design_as_hidden_truth(registry):
    row = _imb()
    row["BPE_CODE"] = "PBO-001"

    report = evaluate_design_readiness(
        _package(site_rows=[_site()], imb_rows=[row]), registry
    )

    leak = next(item for item in report.checks if item.check_id == "TRUTH_LEAK_IMB_BPE_CODE")
    assert leak.object_refs == ("IMB:IMB-001",)
    assert leak.status is ReadinessCheckStatus.BLOCKED
    assert leak.severity.value == "CRITICAL"
    assert report.leak_findings == ("TRUTH_LEAK_IMB_BPE_CODE",)
    assert report.highest_safe_level is DesignReadinessLevel.AUDIT_ONLY


@pytest.mark.parametrize("value", ["NR", " UNKNOWN "])
def test_forbidden_bpe_code_tokens_are_not_treated_as_safe_blanks(registry, value):
    row = _imb()
    row["BPE_CODE"] = value

    report = evaluate_design_readiness(
        _package(site_rows=[_site()], imb_rows=[row]), registry
    )

    assert "TRUTH_LEAK_IMB_BPE_CODE" in report.leak_findings


@pytest.mark.parametrize("role", ["HIDDEN_TRUTH", "ground_truth", "Full_Design_Truth"])
def test_hidden_truth_file_roles_block_design(registry, role):
    report = evaluate_design_readiness(
        _package(site_rows=[_site()], imb_rows=[_imb()], file_roles=("GPKG", role)),
        registry,
    )

    leak = next(item for item in report.checks if item.check_id == "TRUTH_LEAK_FILE_ROLE")
    assert role in leak.evidence_refs
    assert report.highest_safe_level is DesignReadinessLevel.AUDIT_ONLY


def _hidden_dependency_registry(tmp_path):
    path = tmp_path / "hidden-dependency.yaml"
    source = {
        "source_id": "TEST-SOURCE",
        "source_type": "DOCUMENT",
        "uri_or_path": "project/tests/design/test_readiness.py",
        "locator": "hidden dependency fixture",
        "sha256": None,
        "authority": "TEST",
        "license_or_confidentiality": "INTERNAL",
    }
    hidden = {
        "rule_id": "HIDDEN-RULE",
        "rule_version": "1.0.0",
        "title": "Hidden truth fixture",
        "domain": "hidden_fixture",
        "evidence_class": "HIDDEN_TRUTH",
        "lifecycle_status": "PROPOSED",
        "scope_type": "PROJECT",
        "scope_ref": "synthetic-readiness",
        "source_refs": ["TEST-SOURCE"],
        "applies_to": ["IMB.BPE_CODE"],
        "parameters": {},
        "dependencies": [],
        "derivation": None,
        "design_gates": [],
        "notes": None,
        "supersedes": None,
    }
    derived = {
        "rule_id": "RUNTIME-DERIVED",
        "rule_version": "1.0.0",
        "title": "Runtime rule with forbidden dependency",
        "domain": "runtime_fixture",
        "evidence_class": "DERIVED_RULE",
        "lifecycle_status": "ACTIVE",
        "scope_type": "PROJECT",
        "scope_ref": "synthetic-readiness",
        "source_refs": ["TEST-SOURCE"],
        "applies_to": ["IMB.NB_LOC_TOT"],
        "parameters": {},
        "dependencies": ["HIDDEN-RULE"],
        "derivation": "Copies the hidden fixture for a negative test.",
        "design_gates": ["DEMAND_AND_PARTITION"],
        "notes": None,
        "supersedes": None,
    }
    path.write_text(
        yaml.safe_dump(
            {
                "schema_version": "1.0",
                "registry_id": "HIDDEN-DEPENDENCY-TEST",
                "registry_version": "1.0.0",
                "base_registry_ref": None,
                "source_catalog": [source],
                "rules": [hidden, derived],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return load_engineering_rule_registry(
        path, scope_context={"PROJECT": "synthetic-readiness"}
    )


def test_active_runtime_rule_cannot_depend_on_hidden_truth(tmp_path):
    report = evaluate_design_readiness(
        _package(site_rows=[_site()], imb_rows=[_imb()]),
        _hidden_dependency_registry(tmp_path),
    )

    leak = next(item for item in report.checks if item.check_id == "TRUTH_LEAK_RULE_DEPENDENCY")
    assert leak.rule_refs == ("RUNTIME-DERIVED", "HIDDEN-RULE")
    assert report.highest_safe_level is DesignReadinessLevel.AUDIT_ONLY


def test_existing_resources_are_not_leakage_by_layer_presence(registry):
    report = evaluate_design_readiness(
        _package(
            site_rows=[_site()],
            imb_rows=[_imb()],
            boite_rows=[
                {
                    "CODE": "B-1",
                    "INPUT_ROLE": "EXISTING_RESOURCE",
                    "EVIDENCE_STATUS": "SOURCE_CONFIRMED",
                    "geometry": Point(1, 0),
                }
            ],
            ptech_rows=[
                {
                    "CODE": "P-1",
                    "INPUT_ROLE": "EXISTING_RESOURCE",
                    "EVIDENCE_STATUS": "SOURCE_CONFIRMED",
                    "geometry": Point(2, 0),
                }
            ],
            cable_rows=[
                {
                    "CODE": "C-1",
                    "INPUT_ROLE": "EXISTING_RESOURCE",
                    "EVIDENCE_STATUS": "SOURCE_CONFIRMED",
                    "geometry": LineString([(0, 0), (1, 0)]),
                }
            ],
            infrastructure_rows=[
                {
                    "CODE": "I-1",
                    "INPUT_ROLE": "EXISTING_RESOURCE",
                    "EVIDENCE_STATUS": "SOURCE_CONFIRMED",
                    "geometry": LineString([(0, 0), (2, 0)]),
                }
            ],
        ),
        registry,
    )

    assert not any(item.check_id.startswith("TRUTH_LEAK_") for item in report.checks)
    assert report.leak_findings == ()


def test_readiness_is_deterministic_and_does_not_mutate_inputs(registry):
    package = _package(site_rows=[_site()], imb_rows=[_imb()])
    before = {name: frame.to_json() for name, frame in package.layers.items()}

    first = evaluate_design_readiness(package, registry)
    second = evaluate_design_readiness(package, registry)

    assert before == {name: frame.to_json() for name, frame in package.layers.items()}
    assert first.to_dict(include_generated_at=False) == second.to_dict(include_generated_at=False)


def _project_rule(rule_id, domain, parameters, *, gate="ROUTE_CANDIDATE"):
    return {
        "rule_id": rule_id,
        "rule_version": "1.0.0",
        "title": rule_id,
        "domain": domain,
        "evidence_class": "SOURCE_FACT",
        "authority_level": "FORMAL_ENGINEERING",
        "lifecycle_status": "ACTIVE",
        "scope_type": "PROJECT",
        "scope_ref": "synthetic-readiness",
        "source_refs": ["TEST-SPEC"],
        "applies_to": ["INFRASTRUCTURE.ROUTING"],
        "parameters": parameters,
        "dependencies": [],
        "derivation": None,
        "design_gates": [gate],
        "notes": None,
        "supersedes": None,
    }


def _registry_with_project_rules(tmp_path, rules, *, name="project-overlay.yaml"):
    base = Path(__file__).parents[2] / "config" / "engineering_rules" / "base.yaml"
    overlay = tmp_path / name
    overlay.write_text(
        yaml.safe_dump(
            {
                "schema_version": "1.1",
                "registry_id": "READINESS-PROJECT-OVERLAY",
                "registry_version": "1.0.0",
                "base_registry_ref": "FIBERWEAVE-ENGINEERING-BASE@2026-09-29",
                "source_catalog": [
                    {
                        "source_id": "TEST-SPEC",
                        "source_type": "DOCUMENT",
                        "uri_or_path": "project/tests/design/test_readiness.py",
                        "locator": "project rule fixture",
                        "sha256": None,
                        "authority": "TEST",
                        "license_or_confidentiality": "INTERNAL",
                    }
                ],
                "rules": rules,
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return load_engineering_rule_registry(
        base, overlay, scope_context={"PROJECT": "synthetic-readiness"}
    )


def _routing_rule():
    return _project_rule(
        "ROUTING-SUBSTRATE-TEST",
        "routing_substrate",
        {
            "target_layer": "INFRASTRUCTURE",
            "type_field": "TYPE",
            "accepted_types": ["UNDERGROUND"],
            "status_field": "EVIDENCE_STATUS",
            "accepted_statuses": ["SOURCE_CONFIRMED"],
            "role_field": "INPUT_ROLE",
            "accepted_roles": ["EXISTING_RESOURCE", "SURVEY_RESOURCE"],
        },
    )


def _carrier(**updates):
    row = {
        "CODE": "INF-001",
        "TYPE": "UNDERGROUND",
        "EVIDENCE_STATUS": "SOURCE_CONFIRMED",
        "INPUT_ROLE": "EXISTING_RESOURCE",
        "geometry": LineString([(0, 0), (20, 0)]),
    }
    row.update(updates)
    return row


@pytest.mark.parametrize(
    ("output_crs", "crs_status"),
    [(None, "UNKNOWN"), ("EPSG:32631", "UNVERIFIED")],
)
def test_unconfirmed_crs_blocks_route_candidate(tmp_path, output_crs, crs_status):
    report = evaluate_design_readiness(
        _package(
            site_rows=[_site()],
            imb_rows=[_imb()],
            infrastructure_rows=[_carrier()],
            output_crs=output_crs,
            crs_status=crs_status,
        ),
        _registry_with_project_rules(tmp_path, [_routing_rule()]),
    )

    assert "CRS_NOT_CONFIRMED" in {item.check_id for item in report.checks}
    assert report.highest_safe_level is DesignReadinessLevel.DEMAND_AND_PARTITION


def test_confirmed_crs_without_carrier_rule_is_blocked(registry):
    report = evaluate_design_readiness(
        _package(site_rows=[_site()], imb_rows=[_imb()], infrastructure_rows=[_carrier()]),
        registry,
    )

    assert "ROUTABLE_CARRIER_RULE_MISSING" in {item.check_id for item in report.checks}


def test_active_carrier_rule_without_matching_line_is_blocked(tmp_path):
    report = evaluate_design_readiness(
        _package(site_rows=[_site()], imb_rows=[_imb()]),
        _registry_with_project_rules(tmp_path, [_routing_rule()]),
    )

    assert "ROUTABLE_CARRIER_MISSING" in {item.check_id for item in report.checks}


def test_rule_authorized_carrier_allows_route_candidate_with_nonconstruction_warning(tmp_path):
    report = evaluate_design_readiness(
        _package(site_rows=[_site()], imb_rows=[_imb()], infrastructure_rows=[_carrier()]),
        _registry_with_project_rules(tmp_path, [_routing_rule()]),
    )

    assert report.highest_safe_level is DesignReadinessLevel.ROUTE_CANDIDATE
    warning = next(
        item for item in report.checks if item.check_id == "CONSTRUCTION_CONSTRAINTS_UNKNOWN"
    )
    assert warning.context["construction_grade"] is False


@pytest.mark.parametrize(
    ("updates", "expected_check"),
    [
        ({"EVIDENCE_STATUS": "CONFLICT"}, "ROUTABLE_CARRIER_CONFLICT"),
        ({"EVIDENCE_STATUS": "UNVERIFIED"}, "ROUTABLE_CARRIER_CONFLICT"),
        ({"INPUT_ROLE": "DESIGN_RESULT"}, "ROUTABLE_CARRIER_MISSING"),
        ({"TYPE": "FACADE"}, "ROUTABLE_CARRIER_MISSING"),
    ],
)
def test_carrier_must_match_type_status_and_source_role(tmp_path, updates, expected_check):
    report = evaluate_design_readiness(
        _package(
            site_rows=[_site()],
            imb_rows=[_imb()],
            infrastructure_rows=[_carrier(**updates)],
        ),
        _registry_with_project_rules(tmp_path, [_routing_rule()]),
    )

    assert expected_check in {item.check_id for item in report.checks}
    assert report.highest_safe_level is DesignReadinessLevel.DEMAND_AND_PARTITION


def test_cable_geometry_is_not_a_routing_substrate(tmp_path):
    report = evaluate_design_readiness(
        _package(
            site_rows=[_site()],
            imb_rows=[_imb()],
            cable_rows=[{"CODE": "C-1", "geometry": LineString([(0, 0), (20, 0)])}],
        ),
        _registry_with_project_rules(tmp_path, [_routing_rule()]),
    )

    assert "ROUTABLE_CARRIER_MISSING" in {item.check_id for item in report.checks}


def test_confirmed_construction_rule_removes_unknown_constraint_warning(tmp_path):
    construction = _project_rule(
        "CONSTRUCTION-CONSTRAINTS-TEST",
        "construction_constraints",
        {"constraints_confirmed": True},
    )
    report = evaluate_design_readiness(
        _package(site_rows=[_site()], imb_rows=[_imb()], infrastructure_rows=[_carrier()]),
        _registry_with_project_rules(tmp_path, [_routing_rule(), construction]),
    )

    assert report.highest_safe_level is DesignReadinessLevel.ROUTE_CANDIDATE
    assert "CONSTRUCTION_CONSTRAINTS_UNKNOWN" not in {
        item.check_id for item in report.checks
    }


FIBRE_DOMAINS = (
    "equipment_capacity",
    "splitter_policy",
    "cable_structure",
    "reserve_policy",
    "rack_port_policy",
    "rooted_topology",
)


def _fibre_rule(domain, *, evidence_class="SOURCE_FACT", lifecycle="ACTIVE", scope="PROJECT"):
    required = {}
    if domain == "equipment_capacity":
        required = {"BOITE": ["CAPACITE"]}
    elif domain == "cable_structure":
        required = {"CABLE": ["CAPACITE", "MODULO"]}
    rule = _project_rule(
        f"FIBRE-{domain.upper()}",
        domain,
        {"required_fields_by_layer": required},
        gate="FIBRE_DETAIL",
    )
    rule.update({"evidence_class": evidence_class, "lifecycle_status": lifecycle})
    if scope == "SCENARIO":
        rule.update(
            {
                "scope_type": "SCENARIO",
                "scope_ref": "SCENARIO-1",
                "authority_level": "TEST_ONLY",
            }
        )
    return rule


def _resolved_relation(status="RESOLVED"):
    return InputRelation(
        rule_id="TOPOLOGY-TEST",
        rule_version="1.0.0",
        relation_type="DIRECT_REFERENCE",
        confirmation_status="CONFIRMED",
        target_layer="CABLE",
        target_object_code="C-1",
        target_field="ORIGINE",
        reference_code="SITE-001",
        source_layer="SITE",
        source_code="SITE-001",
        resolution_status=status,
    )


def _fibre_package(*, boite_capacity=16, relations=None, extra_boites=None):
    boite_rows = [
        {
            "CODE": "B-1",
            "CAPACITE": boite_capacity,
            "DESIGN_INPUT_ROLE": "EXISTING_RESOURCE",
            "geometry": Point(5, 0),
        },
        *(extra_boites or []),
    ]
    cable_rows = [
        {
            "CODE": "C-1",
            "CAPACITE": 24,
            "MODULO": 12,
            "DESIGN_INPUT_ROLE": "EXISTING_RESOURCE",
            "ORIGINE": "SITE-001",
            "EXTREMITE": "B-1",
            "geometry": LineString([(0, 0), (5, 0)]),
        }
    ]
    return _package(
        site_rows=[_site()],
        imb_rows=[_imb()],
        boite_rows=boite_rows,
        cable_rows=cable_rows,
        infrastructure_rows=[_carrier()],
        relations=relations if relations is not None else [_resolved_relation()],
    )


@pytest.mark.parametrize("missing_domain", FIBRE_DOMAINS)
def test_fibre_detail_requires_every_confirmed_rule_domain(tmp_path, missing_domain):
    rules = [_routing_rule()] + [
        _fibre_rule(domain) for domain in FIBRE_DOMAINS if domain != missing_domain
    ]

    report = evaluate_design_readiness(
        _fibre_package(), _registry_with_project_rules(tmp_path, rules)
    )

    missing = [
        item
        for item in report.checks
        if item.check_id == "FIBRE_RULE_DOMAIN_MISSING"
        and item.context["domain"] == missing_domain
    ]
    assert len(missing) == 1
    assert report.highest_safe_level is DesignReadinessLevel.ROUTE_CANDIDATE


@pytest.mark.parametrize(
    "replacement",
    [
        _fibre_rule("equipment_capacity", lifecycle="PROPOSED"),
        _fibre_rule("equipment_capacity", evidence_class="PENDING_CONFIRM", lifecycle="PROPOSED"),
        _fibre_rule("equipment_capacity", evidence_class="TEST_ASSUMPTION", scope="SCENARIO"),
    ],
)
def test_unconfirmed_or_synthetic_rule_does_not_satisfy_fibre_domain(tmp_path, replacement):
    rules = [_routing_rule(), replacement] + [
        _fibre_rule(domain) for domain in FIBRE_DOMAINS if domain != "equipment_capacity"
    ]

    report = evaluate_design_readiness(
        _fibre_package(), _registry_with_project_rules(tmp_path, rules)
    )

    assert any(
        item.check_id == "FIBRE_RULE_DOMAIN_MISSING"
        and item.context["domain"] == "equipment_capacity"
        for item in report.checks
    )


@pytest.mark.parametrize(
    ("capacity", "expected_check"),
    [
        (None, "CAPACITY_UNKNOWN"),
        ("", "CAPACITY_UNKNOWN"),
        ("UNKNOWN", "CAPACITY_UNKNOWN"),
        ("NR", "CAPACITY_UNKNOWN"),
        (float("nan"), "CAPACITY_UNKNOWN"),
        (0, "CAPACITY_INVALID"),
        (-1, "CAPACITY_INVALID"),
        (10.5, "CAPACITY_INVALID"),
    ],
)
def test_unknown_or_invalid_capacity_blocks_fibre_detail(tmp_path, capacity, expected_check):
    rules = [_routing_rule(), *[_fibre_rule(domain) for domain in FIBRE_DOMAINS]]

    report = evaluate_design_readiness(
        _fibre_package(boite_capacity=capacity),
        _registry_with_project_rules(tmp_path, rules),
    )

    assert expected_check in {item.check_id for item in report.checks}
    assert report.highest_safe_level is DesignReadinessLevel.ROUTE_CANDIDATE


def test_explicit_out_of_scope_unknown_capacity_does_not_block(tmp_path):
    rules = [_routing_rule(), *[_fibre_rule(domain) for domain in FIBRE_DOMAINS]]
    outside = {
        "CODE": "B-OUT",
        "CAPACITE": "UNKNOWN",
        "DESIGN_INPUT_ROLE": "OUT_OF_SCOPE",
        "geometry": Point(50, 0),
    }

    report = evaluate_design_readiness(
        _fibre_package(extra_boites=[outside]),
        _registry_with_project_rules(tmp_path, rules),
    )

    assert report.highest_safe_level is DesignReadinessLevel.FIBRE_DETAIL


@pytest.mark.parametrize("status", ["DANGLING", "AMBIGUOUS"])
def test_unresolved_explicit_relation_blocks_fibre_detail(tmp_path, status):
    rules = [_routing_rule(), *[_fibre_rule(domain) for domain in FIBRE_DOMAINS]]

    report = evaluate_design_readiness(
        _fibre_package(relations=[_resolved_relation(status)]),
        _registry_with_project_rules(tmp_path, rules),
    )

    assert "FIBRE_TOPOLOGY_UNRESOLVED" in {item.check_id for item in report.checks}
    assert report.highest_safe_level is DesignReadinessLevel.ROUTE_CANDIDATE


def test_all_confirmed_fibre_prerequisites_reach_fibre_detail(tmp_path):
    rules = [_routing_rule(), *[_fibre_rule(domain) for domain in FIBRE_DOMAINS]]

    report = evaluate_design_readiness(
        _fibre_package(), _registry_with_project_rules(tmp_path, rules)
    )

    assert report.highest_safe_level is DesignReadinessLevel.FIBRE_DETAIL
    assert report.gate_statuses["FIBRE_DETAIL"] is ReadinessCheckStatus.PASS


def test_non_contiguous_gate_statuses_are_rejected():
    with pytest.raises(ReadinessEvaluationError) as caught:
        _highest_contiguous_gate(
            {
                "AUDIT_ONLY": ReadinessCheckStatus.PASS,
                "DEMAND_AND_PARTITION": ReadinessCheckStatus.BLOCKED,
                "ROUTE_CANDIDATE": ReadinessCheckStatus.PASS,
                "FIBRE_DETAIL": ReadinessCheckStatus.BLOCKED,
            }
        )

    assert caught.value.code == "NON_CONTIGUOUS_GATES"


def test_readiness_public_api_is_importable():
    from cad2gis.design import (
        DesignReadinessReport,
        EngineeringRuleRegistry,
    )
    from cad2gis.design import (
        evaluate_design_readiness as public_evaluate,
    )
    from cad2gis.design import (
        load_engineering_rule_registry as public_load,
    )

    assert DesignReadinessReport.__name__ == "DesignReadinessReport"
    assert EngineeringRuleRegistry.__name__ == "EngineeringRuleRegistry"
    assert public_evaluate is evaluate_design_readiness
    assert public_load is load_engineering_rule_registry


def test_explicit_formal_context_matches_legacy_default(registry):
    package = _package(site_rows=[_site()], imb_rows=[_imb()])

    legacy = evaluate_design_readiness(package, registry)
    explicit = evaluate_design_readiness(
        package,
        registry,
        execution_context=RuleExecutionContext(),
    )

    assert legacy.to_dict(include_generated_at=False) == explicit.to_dict(
        include_generated_at=False
    )
    assert explicit.execution_mode == "FORMAL"
    assert explicit.nonformal_rule_refs == ()
    assert explicit.formal_engineering_approved is False


def test_research_context_reports_nonformal_rules_and_never_claims_construction_grade():
    root = Path(__file__).parents[2]
    context = RuleExecutionContext(
        mode=RuleExecutionMode.RESEARCH,
        profile_id="MOROCCO_OBSERVED",
        project_id="HCA02",
    )
    registry = load_engineering_rule_registry(
        root / "config" / "engineering_rules" / "base.yaml",
        root
        / "config"
        / "engineering_rules"
        / "research"
        / "morocco_observed.yaml",
        execution_context=context,
    )

    report = evaluate_design_readiness(
        _package(site_rows=[_site()], imb_rows=[_imb()]),
        registry,
        execution_context=context,
    )

    assert report.execution_mode == "RESEARCH"
    assert report.formal_engineering_approved is False
    assert report.construction_grade is False
    assert "MRC-HCA02-MIXED-ACCESS-001@1.0.0" in report.nonformal_rule_refs
    assert any(item.startswith("MRC-") for item in report.nonformal_rule_refs)

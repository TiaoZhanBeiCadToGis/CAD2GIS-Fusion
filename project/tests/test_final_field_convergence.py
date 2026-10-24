from __future__ import annotations

from shapely.geometry import LineString

from cad2gis.field_evidence import FieldEvidence, attach_field_evidence, evidence_for
from cad2gis.final_field_convergence import converge_final_fields
from fusion_test_helpers import feature


def test_convergence_completes_late_infrastructure_from_formal_relations() -> None:
    cable = feature("CABLE", "C1", LineString([(0, 0), (10, 0)]), {
        "CODE": "CDI-X-0001",
        "TYPE_CABLE": "DISTRIBUTION",
        "SOURCE_CABLE_HANDLES": '["SRC-1"]',
    })
    infra = feature("INFRASTRUCTURE", "I1", LineString([(0, 0), (10, 0)]), {
        "CODE": "INF-X-0001",
        "SOURCE_CABLE": "CDI-X-0001",
        "SOURCE_CABLE_HANDLES": '["SRC-1"]',
        "TYPE_LOG_NULL_REASON": "NO_UNIQUE_INFRA_NETWORK_ROLE_EVIDENCE",
    })

    report = converge_final_fields([cable, infra], geometry_epsg=3857)

    assert infra.fixed_props["NOM"] == "INF-X-0001"
    assert infra.fixed_props["LONGUEUR"] == 10.0
    assert infra.fixed_props["LENGTH_SOURCE"] == "PROJECTED_EPSG_3857"
    assert infra.fixed_props["TYPE_LOG"] == "DISTRIBUTION"
    assert "TYPE_LOG_NULL_REASON" not in infra.fixed_props
    assert report["by_field"] == {"LONGUEUR": 1, "NOM": 1, "TYPE_LOG": 1}
    assert evidence_for(infra, "TYPE_LOG").source_refs == ("CABLE_CODE:CDI-X-0001",)


def test_convergence_is_idempotent() -> None:
    cable = feature("CABLE", "C1", LineString([(0, 0), (10, 0)]), {
        "CODE": "CDI-X-0001", "TYPE_CABLE": "DISTRIBUTION",
    })
    infra = feature("INFRASTRUCTURE", "I1", LineString([(0, 0), (10, 0)]), {
        "CODE": "INF-X-0001", "SOURCE_CABLE": "CDI-X-0001",
    })

    converge_final_fields([cable, infra], geometry_epsg=3857)
    second = converge_final_fields([cable, infra], geometry_epsg=3857)

    assert second["filled"] == 0
    assert second["invalidated"] == 0
    assert second["conflicts"] == []


def test_convergence_rejects_conflicting_carried_cable_roles() -> None:
    distribution = feature("CABLE", "C1", LineString([(0, 0), (10, 0)]), {
        "CODE": "CDI-X-0001", "TYPE_CABLE": "DISTRIBUTION",
        "SOURCE_CABLE_HANDLES": '["SRC-1"]',
    })
    transport = feature("CABLE", "C2", LineString([(0, 0), (10, 0)]), {
        "CODE": "CTR-X-0001", "TYPE_CABLE": "TRANSPORT",
        "SOURCE_CABLE_HANDLES": '["SRC-2"]',
    })
    infra = feature("INFRASTRUCTURE", "I1", LineString([(0, 0), (10, 0)]), {
        "CODE": "INF-X-0001",
        "SOURCE_CABLE_HANDLES": '["SRC-1", "SRC-2"]',
    })

    report = converge_final_fields(
        [distribution, transport, infra], geometry_epsg=3857,
    )

    assert infra.fixed_props.get("TYPE_LOG") is None
    assert report["unresolved"] == [{
        "handle": "I1",
        "field": "TYPE_LOG",
        "reason": "CONFLICTING_CARRIED_CABLE_ROLES",
        "candidate_roles": ["DISTRIBUTION", "TRANSPORT"],
    }]


def test_convergence_preserves_nonempty_unowned_fields() -> None:
    infra = feature("INFRASTRUCTURE", "I1", LineString([(0, 0), (10, 0)]), {
        "CODE": "INF-X-0001",
        "NOM": "Field survey name",
        "LONGUEUR": 9.5,
    })

    report = converge_final_fields([infra], geometry_epsg=3857)

    assert infra.fixed_props["NOM"] == "Field survey name"
    assert infra.fixed_props["LONGUEUR"] == 9.5
    assert {row["field"] for row in report["conflicts"]} == {"NOM", "LONGUEUR"}


def test_convergence_migrates_source_capacity_evidence_before_defaults() -> None:
    cable = feature("CABLE", "C48", LineString([(0, 0), (10, 0)]), {
        "CODE": "CDI-X-0048",
        "CAPACITE": 48,
        "CAPACITY_SOURCE": "CAD_LAYER",
        "CAPACITY_STATUS": "SOURCE",
        "SOURCE_LAYER": "FO CABLE 48C",
        "SOURCE_HANDLE": "C48",
        "STATUT": "EN PROJET",
        "TYPE_CABLE": "DISTRIBUTION",
    })

    report = converge_final_fields([cable], geometry_epsg=3857)

    assert cable.fixed_props["MODULO"] == 12
    assert cable.fixed_props["TUBE_COUNT"] == 4
    assert evidence_for(cable, "CAPACITE").evidence_level == "SOURCE_STRICT"
    assert report["strict_evidence_migration"]["attached"] >= 1


def test_convergence_keeps_reviewable_cable_defaults_visible_in_comment() -> None:
    base_comment = (
        "PROJECT_ENGINEERING_SUPPLIER=PT FiberHome Technologies Indonesia; "
        "FABRIQUANT=project default; verify selected product; "
        "REF_PRODUIT=generic single-mode description, not manufacturer SKU"
    )
    cable = feature("CABLE", "C48", LineString([(0, 0), (10, 0)]), {
        "COMMENT": base_comment,
        "STATUT": "EN PROJET",
        "TYPE_PROP": "CONSTRUCTION",
    })
    attach_field_evidence(cable, FieldEvidence(
        field="TYPE_PROP",
        value="CONSTRUCTION",
        evidence_level="PROFILE_DEFAULT",
        source_type="PROJECT",
        rule_id="PLANNED_CONSTRUCTION_PROPERTY",
        source_refs=("STATUT", "FIELD_DEPENDENCY_CONTRACT"),
        confidence=0.55,
        scope="DRAWING_PROFILE",
    ))

    converge_final_fields([cable], geometry_epsg=3857)

    assert cable.fixed_props["COMMENT"] == (
        base_comment + "; INFERRED_DEFAULTS=REVIEWABLE"
    )
    assert len(cable.fixed_props["COMMENT"]) <= 254


def test_reviewable_marker_preserves_long_comments_and_is_idempotent() -> None:
    from cad2gis.final_field_convergence import _mark_reviewable_cable_comment

    cable = feature("CABLE", "C1", LineString([(0, 0), (10, 0)]), {
        "COMMENT": "x" * 240,
    })
    attach_field_evidence(cable, FieldEvidence(
        field="TYPE_PROP", value="CONSTRUCTION", evidence_level="PROFILE_DEFAULT",
        source_type="PROJECT", rule_id="ANY_REVIEWED_RULE", source_refs=("STATUT",),
        confidence=0.55, scope="DRAWING_PROFILE",
    ))
    assert _mark_reviewable_cable_comment(cable) == "omitted_due_length"
    assert cable.fixed_props["COMMENT"] == "x" * 240
    cable.fixed_props["COMMENT"] = "supplier note"
    assert _mark_reviewable_cable_comment(cable) == "updated"
    assert _mark_reviewable_cable_comment(cable) == "unchanged"
    assert cable.fixed_props["COMMENT"].count("INFERRED_DEFAULTS=REVIEWABLE") == 1


def test_reviewable_marker_does_not_label_source_fact_as_default() -> None:
    from cad2gis.final_field_convergence import _mark_reviewable_cable_comment

    cable = feature("CABLE", "C1", LineString([(0, 0), (10, 0)]), {"COMMENT": "source note"})
    attach_field_evidence(cable, FieldEvidence(
        field="CAPACITE", value=48, evidence_level="SOURCE_STRICT",
        source_type="TEXT", rule_id="SOURCE_TEXT", source_refs=("text-handle",),
        confidence=0.9, scope="OBJECT",
    ))
    assert _mark_reviewable_cable_comment(cable) == "unchanged"
    assert cable.fixed_props["COMMENT"] == "source note"

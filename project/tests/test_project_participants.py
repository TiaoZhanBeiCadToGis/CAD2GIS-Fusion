# -*- coding: utf-8 -*-

import ezdxf
from shapely.geometry import Point

from cad2gis.field_evidence import FieldEvidence, attach_field_evidence, evidence_for
from cad2gis.models import CADPrimitive, GISFeature
from cad2gis.config import AppConfig
from cad2gis.context import PipelineContext
from cad2gis.pipeline import Pipeline
from cad2gis.project_participants import (
    apply_project_participant_fields,
    extract_embedded_text_evidence,
    extract_project_participants,
)
from cad2gis.project_profile import refresh_field_fill_summary


def _text(handle: str, value: str, x: float, y: float) -> CADPrimitive:
    return CADPrimitive(
        handle=handle,
        entity_type="TEXT",
        layer="TITLE",
        geometry=Point(x, y),
        text_content=value,
        block_attrs={"spatial_role": "TITLE_BLOCK"},
        source_file="drawing.dwg",
    )


def _feature(handle: str, layer: str, *, source_layer: str = "") -> GISFeature:
    codes = {
        "SITE": "4102011",
        "BOITE": "4103011",
        "PTECH": "4104011",
        "CABLE": "4203011",
        "INFRASTRUCTURE": "4204011",
    }
    return GISFeature(
        handle=handle,
        feature_type=layer,
        standard_code=codes[layer],
        layer=layer,
        geometry=Point(0, 0),
        source_file="drawing.dwg",
        fixed_props={"SOURCE_LAYER": source_layer},
    )


def test_extracts_morocco_owner_and_engineering_supplier_from_dwg_evidence():
    annotations = [
        _text("R1", "MASTER OF WORK:", 0, 10),
        _text("R2", "ENTREPRISE:", 10, 10),
        _text("C1", "FiberHome", 10, 8),
    ]
    embedded = [{
        "text": "INWI",
        "context": "OLE_FALLBACK_BLOCK",
        "block": "A$C-logo",
        "source_ref": "BLOCK:A$C-logo:TEXT:1",
    }]

    report = extract_project_participants(annotations, embedded)

    assert report["operator"]["canonical_name"] == "INWI"
    assert report["operator"]["project_role"] == "PROJECT_OWNER_OPERATOR"
    assert report["operator"]["confidence"] == 0.92
    assert report["engineering_supplier"]["canonical_name"] == "FiberHome"
    assert report["engineering_supplier"]["project_role"] == "ENGINEERING_SUPPLIER"
    assert report["source"] == "DWG_TITLE_BLOCK"


def test_title_anchors_rescue_mispartitioned_company_text_without_leaking_legend():
    annotations = [
        _text("R1", "MASTER OF WORK:", 0, 10),
        _text("R2", "ENTREPRISE:", 10, 10),
        _text("C1", "FiberHome", 10, 7),
        _text("L1", "Manhole INWI", 0, -50),
    ]
    for annotation in annotations:
        annotation.block_attrs = {"spatial_role": "PHYSICAL"}
    embedded = [{
        "text": "INWI",
        "context": "OLE_FALLBACK_BLOCK",
        "block": "A$C-logo",
        "source_ref": "BLOCK:A$C-logo:TEXT:1",
    }]

    report = extract_project_participants(annotations, embedded)

    assert report["operator"]["canonical_name"] == "INWI"
    assert report["operator"]["project_role"] == "PROJECT_OWNER_OPERATOR"
    assert report["engineering_supplier"]["canonical_name"] == "FiberHome"
    assert "DWG_TEXT:L1" not in report["operator"]["source_refs"]


def test_single_role_anchor_rescues_nearby_registered_company_when_mispartitioned():
    annotations = [
        _text("R1", "CLIENT", 0, 10),
        _text("C1", "INWI", 0, 8),
    ]
    for annotation in annotations:
        annotation.block_attrs = {"spatial_role": "PHYSICAL"}

    report = extract_project_participants(annotations, [])

    assert report["operator"]["canonical_name"] == "INWI"
    assert report["operator"]["project_role"] == "PROJECT_OWNER_OPERATOR"


def test_extracts_indonesia_operator_and_supplier_but_not_legend_telkom():
    embedded = [
        {
            "text": "PT. EKA MAS REPUBLIK",
            "context": "PAPERSPACE_BLOCK",
            "layout": "FDT-01",
            "block": "ETIKET EMR-NEW 2026",
            "source_ref": "LAYOUT:FDT-01:BLOCK:ETIKET:TEXT:1",
        },
        {
            "text": "MyRepublic Plaza 1st Floor",
            "context": "PAPERSPACE_BLOCK",
            "layout": "FDT-01",
            "block": "ETIKET EMR-NEW 2026",
            "source_ref": "LAYOUT:FDT-01:BLOCK:ETIKET:TEXT:2",
        },
        {
            "text": "PT. FIBERHOME TECHNOLOGIES INDONESIA",
            "context": "PAPERSPACE_BLOCK",
            "layout": "FDT-01",
            "block": "ETIKET EMR-NEW 2026",
            "source_ref": "LAYOUT:FDT-01:BLOCK:ETIKET:TEXT:3",
        },
        {
            "text": "RUMAH KABEL TELKOM",
            "context": "PAPERSPACE_BLOCK",
            "layout": "FDT-01",
            "block": "ETIKET EMR-NEW 2026",
            "source_ref": "LAYOUT:FDT-01:BLOCK:ETIKET:TEXT:4",
        },
    ]

    report = extract_project_participants([], embedded)

    assert report["operator"]["canonical_name"] == "PT Eka Mas Republik (MyRepublic)"
    assert report["operator"]["project_role"] == "NETWORK_OPERATOR_OWNER_CANDIDATE"
    assert report["engineering_supplier"]["canonical_name"] == "PT FiberHome Technologies Indonesia"
    assert all(item["canonical_name"] != "TELKOM" for item in report["participants"])


def test_applies_project_defaults_and_object_operator_override_with_evidence():
    report = {
        "source": "DWG_TITLE_BLOCK",
        "operator": {
            "canonical_name": "PT Eka Mas Republik (MyRepublic)",
            "project_role": "NETWORK_OPERATOR_OWNER_CANDIDATE",
            "confidence": 0.84,
            "source_refs": ["LAYOUT:FDT-01:BLOCK:ETIKET:TEXT:1"],
        },
        "engineering_supplier": {
            "canonical_name": "PT FiberHome Technologies Indonesia",
            "project_role": "ENGINEERING_SUPPLIER",
            "confidence": 0.98,
            "source_refs": ["LAYOUT:FDT-01:BLOCK:ETIKET:TEXT:3"],
        },
        "participants": [],
    }
    planned_box = _feature("B1", "BOITE")
    telkom_site = _feature("S1", "SITE", source_layer="RUMAH KABEL TELKOM")

    result = apply_project_participant_fields([planned_box, telkom_site], report)

    assert planned_box.fixed_props["PROPRIETAIRE"] == "PT Eka Mas Republik (MyRepublic)"
    assert planned_box.fixed_props["GESTIONNAIRE"] == "PT Eka Mas Republik (MyRepublic)"
    assert "PROJECT_ENGINEERING_SUPPLIER=PT FiberHome Technologies Indonesia" in planned_box.fixed_props["COMMENT"]
    assert evidence_for(planned_box, "PROPRIETAIRE").evidence_level == "RULE_INFERRED"
    assert evidence_for(planned_box, "PROPRIETAIRE").confidence < evidence_for(planned_box, "GESTIONNAIRE").confidence

    assert telkom_site.fixed_props["PROPRIETAIRE"] == "TELKOM"
    assert telkom_site.fixed_props["GESTIONNAIRE"] == "TELKOM"
    assert evidence_for(telkom_site, "PROPRIETAIRE").evidence_level == "SOURCE_STRICT"
    assert result["object_overrides"] == 1


def test_existing_manual_participant_value_is_not_overwritten():
    report = {
        "operator": {
            "canonical_name": "INWI",
            "project_role": "PROJECT_OWNER_OPERATOR",
            "source_refs": ["DWG_TEXT:1"],
        },
        "engineering_supplier": {},
    }
    feature = _feature("P1", "PTECH", source_layer="MANHOLE INWI")
    feature.fixed_props["PROPRIETAIRE"] = "HUMAN VERIFIED OWNER"

    apply_project_participant_fields([feature], report)

    assert feature.fixed_props["PROPRIETAIRE"] == "HUMAN VERIFIED OWNER"
    assert feature.fixed_props["GESTIONNAIRE"] == "INWI"


def test_extracts_nested_paperspace_title_text_directly_from_dxf_document():
    doc = ezdxf.new("R2013")
    block = doc.blocks.new("TITLE BLOCK")
    block.add_text("PT. EKA MAS REPUBLIK", dxfattribs={"insert": (10, 20)})
    block.add_text(
        "PT. FIBERHOME TECHNOLOGIES INDONESIA",
        dxfattribs={"insert": (10, 10)},
    )
    layout = doc.layouts.new("FDT-01")
    layout.add_blockref("TITLE BLOCK", (0, 0))

    rows = extract_embedded_text_evidence(doc)

    assert {row["text"] for row in rows} == {
        "PT. EKA MAS REPUBLIK",
        "PT. FIBERHOME TECHNOLOGIES INDONESIA",
    }
    assert all(row["context"] == "PAPERSPACE_BLOCK" for row in rows)
    assert all(row["layout"] == "FDT-01" for row in rows)


def test_explicit_owner_anchor_wins_over_unanchored_operator_candidate():
    annotations = [
        _text("R1", "CLIENT", 0, 10),
        _text("C1", "INWI", 0, 8),
    ]
    embedded = [{
        "text": "PT. EKA MAS REPUBLIK",
        "context": "PAPERSPACE_BLOCK",
        "layout": "SHEET-1",
        "block": "TITLE",
        "source_ref": "LAYOUT:SHEET-1:BLOCK:TITLE:TEXT:1",
    }]

    report = extract_project_participants(annotations, embedded)

    assert report["operator"]["canonical_name"] == "INWI"
    assert report["operator"]["project_role"] == "PROJECT_OWNER_OPERATOR"


def test_multiple_unanchored_operator_candidates_require_review():
    embedded = [
        {
            "text": "INWI",
            "context": "PAPERSPACE_BLOCK",
            "layout": "SHEET-1",
            "block": "TITLE",
            "source_ref": "LAYOUT:SHEET-1:BLOCK:TITLE:TEXT:1",
        },
        {
            "text": "PT. EKA MAS REPUBLIK",
            "context": "PAPERSPACE_BLOCK",
            "layout": "SHEET-1",
            "block": "TITLE",
            "source_ref": "LAYOUT:SHEET-1:BLOCK:TITLE:TEXT:2",
        },
    ]

    report = extract_project_participants([], embedded)

    assert report["operator"] is None
    assert any(item["reason"] == "AMBIGUOUS_NETWORK_OPERATOR" for item in report["review"])


def test_unknown_company_next_to_client_anchor_is_extracted_without_registry():
    annotations = [
        _text("R1", "CLIENT", 0, 10),
        _text("C1", "ACME NETWORKS LTD", 0, 8),
    ]

    report = extract_project_participants(annotations, [])

    assert report["operator"]["canonical_name"] == "ACME NETWORKS LTD"
    assert report["operator"]["project_role"] == "PROJECT_OWNER_OPERATOR"
    assert report["operator"]["source_refs"] == ["DWG_TEXT:C1", "DWG_TEXT:R1"]


def test_technical_legend_terms_near_title_roles_are_not_treated_as_companies():
    annotations = [
        _text("R1", "CLIENT", 0, 10),
        _text("T1", "Fibre Optic Closure", 0, 8),
        _text("R2", "ENTREPRISE", 10, 10),
        _text("T2", "FTTH Optical Fiber Network", 10, 8),
    ]

    report = extract_project_participants(annotations, [])

    assert report["operator"] is None
    assert report["engineering_supplier"] is None
    assert report["participants"] == []


def test_embedded_role_anchor_resolves_unknown_company_in_same_title_block():
    embedded = [
        {
            "text": "ENGINEERING COMPANY",
            "context": "PAPERSPACE_BLOCK",
            "layout": "SHEET-1",
            "block": "TITLE",
            "point": [0, 10],
            "source_ref": "LAYOUT:SHEET-1:BLOCK:TITLE:TEXT:1",
        },
        {
            "text": "ACME DESIGN CORP",
            "context": "PAPERSPACE_BLOCK",
            "layout": "SHEET-1",
            "block": "TITLE",
            "point": [0, 8],
            "source_ref": "LAYOUT:SHEET-1:BLOCK:TITLE:TEXT:2",
        },
    ]

    report = extract_project_participants([], embedded)

    assert report["engineering_supplier"]["canonical_name"] == "ACME DESIGN CORP"
    assert report["engineering_supplier"]["project_role"] == "ENGINEERING_SUPPLIER"


def test_extracts_insert_instance_attributes_from_paperspace():
    doc = ezdxf.new("R2013")
    block = doc.blocks.new("TITLE ATTR BLOCK")
    block.add_attdef("ROLE", insert=(0, 10), text="CLIENT")
    block.add_attdef("COMPANY", insert=(0, 8), text="")
    layout = doc.layouts.new("SHEET-1")
    insert = layout.add_blockref("TITLE ATTR BLOCK", (0, 0))
    insert.add_attrib("COMPANY", "ACME NETWORKS LTD", insert=(0, 8))

    rows = extract_embedded_text_evidence(doc)

    assert "ACME NETWORKS LTD" in {row["text"] for row in rows}
    assert any(row["source_ref"].endswith(":ATTRIB:" + insert.attribs[0].dxf.handle) for row in rows)


def test_role_in_nested_child_block_links_company_in_parent_title_block():
    doc = ezdxf.new("R2013")
    role_block = doc.blocks.new("ROLE CELL")
    role_block.add_text("CONTRACTOR", dxfattribs={"insert": (0, 10)})
    title_block = doc.blocks.new("MAIN TITLE")
    title_block.add_blockref("ROLE CELL", (0, 0))
    title_block.add_text("ACME DESIGN CORP", dxfattribs={"insert": (0, 8)})
    layout = doc.layouts.new("SHEET-1")
    layout.add_blockref("MAIN TITLE", (0, 0))

    rows = extract_embedded_text_evidence(doc)
    report = extract_project_participants([], rows)

    assert report["engineering_supplier"]["canonical_name"] == "ACME DESIGN CORP"
    assert report["engineering_supplier"]["project_role"] == "ENGINEERING_SUPPLIER"


def test_supplier_comment_keeps_existing_comment_evidence_and_uses_audit_field():
    feature = _feature("B1", "BOITE")
    feature.fixed_props["COMMENT"] = "SOURCE_NOTE=CAD_LABEL"
    attach_field_evidence(feature, FieldEvidence(
        field="COMMENT",
        value="SOURCE_NOTE=CAD_LABEL",
        evidence_level="SOURCE_STRICT",
        source_type="SOURCE",
        rule_id="CAD_COMMENT",
        source_refs=("DWG_TEXT:NOTE1",),
        confidence=1.0,
        scope="OBJECT",
    ))
    report = {
        "operator": {},
        "engineering_supplier": {
            "canonical_name": "FiberHome",
            "project_role": "ENGINEERING_SUPPLIER",
            "confidence": 0.96,
            "source_refs": ["DWG_TEXT:FH1"],
        },
    }

    apply_project_participant_fields([feature], report)

    assert feature.fixed_props["COMMENT"].startswith("PROJECT_ENGINEERING_SUPPLIER=FiberHome;")
    assert evidence_for(feature, "COMMENT").rule_id == "CAD_COMMENT"
    supplier_evidence = evidence_for(feature, "PROJECT_ENGINEERING_SUPPLIER")
    assert supplier_evidence.value == "FiberHome"
    assert supplier_evidence.source_refs == ("DWG_TEXT:FH1",)


def test_field_fill_summary_can_be_refreshed_after_late_participant_fill():
    feature = _feature("B1", "BOITE")
    report = {
        "field_null_summary": {
            "BOITE": {
                "features": 1,
                "missing": {"PROPRIETAIRE": 1, "GESTIONNAIRE": 1},
                "reason": "NO_SOURCE_OR_CONFIRMED_PROJECT_DATA",
            },
        },
    }
    participant_report = {
        "operator": {
            "canonical_name": "INWI",
            "project_role": "PROJECT_OWNER_OPERATOR",
            "source_refs": ["DWG_TEXT:1"],
        },
        "engineering_supplier": {},
    }
    apply_project_participant_fields([feature], participant_report)

    refresh_field_fill_summary([feature], report)

    assert "PROPRIETAIRE" not in report["field_null_summary"]["BOITE"]["missing"]
    assert "GESTIONNAIRE" not in report["field_null_summary"]["BOITE"]["missing"]


def test_pipeline_final_evidence_report_refreshes_after_all_field_stages():
    feature = _feature("I1", "BOITE")
    feature.fixed_props["BPE_CODE"] = "PBO-001"
    ctx = PipelineContext(gis_features=[feature])
    ctx.stats["field_fill_report"] = {
        "field_null_summary": {
            "BOITE": {
                "features": 1,
                "missing": {"BPE_CODE": 1},
                "reason": "NO_SOURCE_OR_CONFIRMED_PROJECT_DATA",
            },
        },
    }
    ctx.stats["project_participants"] = {"participants": []}
    pipeline = Pipeline(AppConfig().load(), enable_llm=False)

    pipeline._stage4e_finalize_field_evidence(ctx)

    report = ctx.stats["field_fill_report"]
    assert "BPE_CODE" not in report["field_null_summary"]["BOITE"]["missing"]
    assert "field_evidence_validation" in report
    assert report["project_participants"] == {"participants": []}

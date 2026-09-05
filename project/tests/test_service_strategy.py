import pytest
from shapely.geometry import Point, Polygon

from cad2gis.models import CADPrimitive, GISFeature
from cad2gis.service_strategy import (
    detect_service_strategy,
    resolve_pipeline_capabilities,
    resolve_service_relationships,
)


def _annotation(handle, layer, text, point):
    return CADPrimitive(
        handle=handle,
        entity_type="TEXT",
        layer=layer,
        geometry=point,
        text_content=text,
        source_file="sample.dxf",
    )


def _primitive(handle, layer, geometry):
    return CADPrimitive(
        handle=handle,
        entity_type="HATCH" if geometry.geom_type == "Polygon" else "LINE",
        layer=layer,
        geometry=geometry,
        is_closed=geometry.geom_type == "Polygon",
        source_file="sample.dxf",
    )


def _boite(handle, boite_type, point):
    return GISFeature(
        handle=handle,
        feature_type="BOITE",
        standard_code="4103011",
        geometry=point,
        layer="BOITE",
        source_file="sample.dxf",
        confidence=1.0,
        category_type="thing",
        source_crs=3857,
        fixed_props={
            "CODE": handle,
            "TYPE": boite_type,
            "SOURCE_HANDLE": handle,
        },
    )


def _homepass_evidence():
    return (
        [_boite("FAT-1", "FAT", Point(5, 5))],
        [_annotation("HOME-1", "Home Number", "1", Point(2, 2))],
        [_primitive(
            "FAT-AREA-1",
            "FAT AREA FDT 1",
            Polygon([(0, 0), (10, 0), (10, 10), (0, 10)]),
        )],
    )


def _building_evidence():
    return (
        [_boite("PBO-1", "PBO", Point(5, 5))],
        [_annotation("IMM-1", "TEXT", "Imm 01", Point(2, 2))],
        [_primitive(
            "BUILDING-1",
            "outline",
            Polygon([(0, 0), (10, 0), (10, 10), (0, 10)]),
        )],
    )


def test_selects_homepass_fat_area_from_structural_evidence():
    features, annotations, primitives = _homepass_evidence()

    result = detect_service_strategy(
        features, annotations, primitives, configured="auto",
    )

    assert result["selected"] == "homepass_fat_area"
    assert result["evidence"]["homepass_annotations"] == 1
    assert result["evidence"]["fat_area_primitives"] == 1
    assert result["evidence"]["fat_boites"] == 1


def test_selects_terminal_pbo_building_from_structural_evidence():
    features, annotations, primitives = _building_evidence()

    result = detect_service_strategy(
        features, annotations, primitives, configured="auto",
    )

    assert result["selected"] == "terminal_pbo_building"
    assert result["evidence"]["building_labels"] == 1
    assert result["evidence"]["building_boundary_primitives"] == 1
    assert result["evidence"]["service_pbos"] == 1


def test_selects_hybrid_when_both_evidence_contracts_are_present():
    home_features, home_annotations, home_primitives = _homepass_evidence()
    building_features, building_annotations, building_primitives = _building_evidence()

    result = detect_service_strategy(
        home_features + building_features,
        home_annotations + building_annotations,
        home_primitives + building_primitives,
        configured="auto",
    )

    assert result["selected"] == "hybrid"


def test_selects_conservative_when_no_contract_is_complete():
    result = detect_service_strategy([], [], [], configured="auto")

    assert result["selected"] == "conservative"
    assert result["reason"] == "NO_COMPLETE_SERVICE_EVIDENCE_CONTRACT"


def test_explicit_strategy_override_is_reported_and_validated():
    result = detect_service_strategy(
        [], [], [], configured="homepass_fat_area",
    )

    assert result["selected"] == "homepass_fat_area"
    assert result["selection_source"] == "EXPLICIT_CONFIGURATION"
    with pytest.raises(ValueError, match="Unsupported service resolution strategy"):
        detect_service_strategy([], [], [], configured="country_guess")


def test_orchestrator_runs_homepass_resolver_from_settings():
    features, annotations, primitives = _homepass_evidence()
    reviews = []

    result = resolve_service_relationships(
        features,
        annotations,
        primitives,
        "sample.dxf",
        3857,
        review_features=reviews,
        settings={
            "service_resolution_strategy": "auto",
            "homepass_annotation_layers": ["Home Number"],
            "homepass_area_layers": ["FAT AREA FDT 1"],
            "homepass_service_boite_types": ["FAT"],
            "homepass_area_boite_tolerance": 0.5,
            "homepass_code_prefix": "IDN-TST-BAT",
        },
    )

    imbs = [item for item in features if item.standard_code == "4101011"]
    assert result["selected"] == "homepass_fat_area"
    assert result["added"] == 1
    assert result["homepass"]["unique_area_boite_assignments"] == 1
    assert len(imbs) == 1
    assert imbs[0].fixed_props["BPE_CODE"] == "FAT-1"


def test_orchestrator_uses_capability_plan_instead_of_country_or_explicit_route():
    features, annotations, primitives = _homepass_evidence()

    class _Plan:
        service_strategy = "homepass_fat_area"

    result = resolve_service_relationships(
        features,
        annotations,
        primitives,
        "sample.dxf",
        3857,
        settings={
            "service_resolution_strategy": "conservative",
            "homepass_annotation_layers": ["Home Number"],
            "homepass_area_layers": ["FAT AREA FDT 1"],
            "homepass_service_boite_types": ["FAT"],
            "homepass_area_boite_tolerance": 0.5,
            "homepass_code_prefix": "TST-BAT",
        },
        strategy_plan=_Plan(),
    )

    assert result["selected"] == "homepass_fat_area"
    assert result["strategy"]["selection_source"] == "CAPABILITY_PLAN"
    assert result["strategy"]["legacy_selected"] == "conservative"
    assert result["strategy"]["executed_selected"] == "homepass_fat_area"


def test_orchestrator_conservative_route_changes_no_business_features():
    features = [_boite("FAT-1", "FAT", Point(5, 5))]

    result = resolve_service_relationships(
        features,
        [],
        [],
        "sample.dxf",
        3857,
        settings={"service_resolution_strategy": "auto"},
    )

    assert result["selected"] == "conservative"
    assert result["added"] == 0
    assert len(features) == 1


def test_pipeline_capabilities_are_opt_in_and_country_independent():
    defaults = resolve_pipeline_capabilities({})
    reviewed = resolve_pipeline_capabilities({
        "derive_immeubles_from_text": True,
        "collapse_retraced_network_routes": True,
        "require_fat_ptech_colocation": True,
        "fat_ptech_distance": 12.5,
        "emit_ptech_review_candidates": False,
    })

    assert defaults == {
        "derive_immeubles_from_text": False,
        "collapse_retraced_network_routes": False,
        "require_fat_ptech_colocation": False,
        "fat_ptech_distance": 15.0,
        "emit_ptech_review_candidates": True,
    }
    assert reviewed == {
        "derive_immeubles_from_text": True,
        "collapse_retraced_network_routes": True,
        "require_fat_ptech_colocation": True,
        "fat_ptech_distance": 12.5,
        "emit_ptech_review_candidates": False,
    }

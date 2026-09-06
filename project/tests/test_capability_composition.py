from cad2gis.capability_detection import detect_source_capabilities
from cad2gis.capability_plan import build_strategy_plan
from cad2gis.network_postprocessor import BUSINESS_LAYER_BY_CODE
from cad2gis.service_strategy import resolve_service_relationships
from tests.fixtures.capability_composition import hybrid_fixture


def test_anonymous_hybrid_drawing_runs_both_service_resolvers_without_duplicates():
    fixture = hybrid_fixture()
    report = detect_source_capabilities(
        fixture.primitives, fixture.annotations, fixture.config,
    )
    plan = build_strategy_plan(report)

    reviews = []
    result = resolve_service_relationships(
        fixture.features,
        fixture.annotations,
        fixture.primitives,
        "anonymous.dxf",
        3857,
        review_features=reviews,
        settings=fixture.service_settings,
        strategy_plan=plan,
        network_root_geometry=fixture.features[0].geometry,
    )

    imbs = [
        item for item in fixture.features
        if BUSINESS_LAYER_BY_CODE.get(str(item.standard_code)) == "IMB"
    ]
    assert plan.service_strategy == "hybrid"
    assert result["selected"] == "hybrid"
    assert {item.fixed_props["SOURCE_HANDLE"] for item in imbs} == {
        "IMM-TEXT", "HOME-TEXT",
    }
    assert result["deduplicated_imbs"] == 0
    assert not any(item.handle == "UNKNOWN-1" for item in fixture.features)


def test_unknown_dialect_without_complete_evidence_is_conservative():
    fixture = hybrid_fixture()
    fixture.config["capabilities"]["homepass_area_service"]["authorized"] = False
    fixture.config["capabilities"]["terminal_building_service"]["authorized"] = False

    plan = build_strategy_plan(detect_source_capabilities(
        fixture.primitives, fixture.annotations, fixture.config,
    ))

    assert plan.service_strategy == "conservative"

from types import SimpleNamespace

from cad2gis.service_strategy import compare_service_execution


def test_safe_plan_can_refuse_legacy_requested_strategy():
    decision = {"legacy_selected": "homepass_fat_area", "executed_selected": "conservative"}
    result = compare_service_execution(decision, SimpleNamespace(service_strategy="conservative"), enforced=True)
    assert result["match"]
    assert result["actual"] == "conservative"
    assert result["legacy_requested"] == "homepass_fat_area"


def test_actual_execution_drift_still_fails_comparison():
    result = compare_service_execution({"executed_selected": "homepass_fat_area"}, SimpleNamespace(service_strategy="conservative"), enforced=True)
    assert not result["match"]
    assert result["enforced"]

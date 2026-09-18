from scripts.check_release import is_forbidden_generated_path


def test_release_check_allows_tracked_canonical_deliveries():
    assert not is_forbidden_generated_path(
        "project/data/output/final/Indonesia/gpkg/current.gpkg"
    )
    assert not is_forbidden_generated_path(
        "project/data/output/final/Morocco/Shape/CABLE.qml"
    )


def test_release_check_still_rejects_runtime_and_design_outputs():
    assert is_forbidden_generated_path(
        "project/data/output/final/Indonesia/design/gap_inventory.json"
    )
    assert is_forbidden_generated_path("project/data/output/run-123/result.gpkg")
    assert is_forbidden_generated_path("project/data/temp/task/result.json")
    assert is_forbidden_generated_path("web/dist/index.html")

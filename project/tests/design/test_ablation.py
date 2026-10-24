from shapely.geometry import LineString, Point, Polygon, mapping

from cad2gis.design.ablation import run_snapshot_ablation


def _object(role, code, geometry, **properties):
    return {
        "id": f"{role}:{code}",
        "role": role,
        "code": code,
        "geometry": mapping(geometry),
        "properties": {"CODE": code, **properties},
    }


def _snapshot():
    return {
        "crs": "EPSG:32629",
        "objects": [
            _object("SITE", "S", Point(0, 0)),
            _object("BOITE", "B", Point(10, 0), TYPE="PBO", CAPACITE=24),
            _object("CABLE", "C", LineString([(0, 0), (10, 0)]), ORIGINE="S", EXTREMITE="B", CAPACITE=24, CODE_INFRA="R"),
            _object("INFRASTRUCTURE", "R", LineString([(0, 0), (10, 0)]), TYPE="AERIEN"),
            _object("IMB", "I", Point(12, 0), BPE_CODE="B", NB_LOC_TOT=2),
            _object("ZPM", "Z", Polygon([(-1, -1), (20, -1), (20, 1), (-1, 1)])),
            _object("ZNRO", "N", Polygon([(-1, -1), (20, -1), (20, 1), (-1, 1)])),
        ],
    }


def test_service_relation_ablation_breaks_evidenced_premise_service():
    result = run_snapshot_ablation(_snapshot())

    assert result["baseline"]["network"]["connected_premises"] == 1
    service = result["ablations"]["service_relations"]
    assert service["deltas_vs_baseline"]["connected_premises"] == -1
    assert service["deltas_vs_baseline"]["network_edges"] == -1


def test_omitted_modules_are_explicitly_unavailable_and_agent_is_evidence_bound():
    result = run_snapshot_ablation(_snapshot())

    assert result["baseline"]["agent"]["available"] is True
    assert result["baseline"]["agent"]["evidence_bound"] is True
    assert result["baseline"]["agent"]["automatic_apply"] is False
    assert result["ablations"]["quantities_module"]["metrics"]["quantities"]["available"] is False
    assert result["ablations"]["reliability_module"]["metrics"]["reliability"]["available"] is False
    assert result["ablations"]["agent_module"]["metrics"]["agent"]["available"] is False


def test_unique_geometry_can_replace_explicit_endpoint_fields_when_data_are_clean():
    """The report must not overclaim endpoint fields as irreplaceable evidence."""
    result = run_snapshot_ablation(_snapshot())

    endpoint = result["ablations"]["topology_endpoints"]
    assert endpoint["deltas_vs_baseline"]["connected_premises"] == 0
    assert endpoint["metrics"]["network"]["issues"] == result["baseline"]["network"]["issues"]

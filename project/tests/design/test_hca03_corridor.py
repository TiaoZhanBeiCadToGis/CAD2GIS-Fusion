from __future__ import annotations

from dataclasses import replace

import geopandas as gpd
import pandas as pd
from cad2gis.design import (
    Hca03DesignObjective,
    plan_hca03_corridor_alternatives,
)
from shapely.geometry import LineString, Point
from tests.design.test_hca03_incremental_planning import (
    NOW,
    RULE_DIGEST,
    _plan,
    _scenario,
)


def _carrier_layers():
    source = _scenario("minimal")
    layers = {name: frame.copy(deep=True) for name, frame in source.public_layers.items()}
    crs = layers["IMB"].crs
    target = layers["IMB"].loc[layers["IMB"]["STATUT"].eq("EN PROJET")].iloc[0].geometry
    x, y = target.x, target.y
    chamber_points = [
        Point(x, y),
        Point(x + 0.000137, y + 0.000019),
        Point(x + 0.000391, y + 0.000073),
        Point(x + 0.000887, y + 0.000211),
        Point(x + 1.0, y + 1.0),
        Point(x + 1.001, y + 1.0),
    ]
    layers["PTECH"] = gpd.GeoDataFrame(
        {
            "CODE": ["CH-1", "CH-2", "CH-3", "CH-4", "CH-X1", "CH-X2"],
            "TYPE": ["CHAMBRE"] * 6,
            "STATUT": ["DEPLOYE"] * 6,
        },
        geometry=chamber_points,
        crs=crs,
    )
    layers["INFRASTRUCTURE"] = gpd.GeoDataFrame(
        {
            "CODE": ["INF-1", "INF-2", "INF-3", "INF-X"],
            "TYPE": ["SOUTERRAIN"] * 4,
            "STATUT": ["DEPLOYE"] * 4,
            "ORIGINE": ["CH-1", "CH-2", "CH-3", "CH-X1"],
            "EXTREMITE": ["CH-2", "CH-3", "CH-4", "CH-X2"],
        },
        geometry=[
            LineString(chamber_points[0:2]),
            LineString(chamber_points[1:3]),
            LineString(chamber_points[2:4]),
            LineString(chamber_points[4:6]),
        ],
        crs=crs,
    )
    bpe_codes = ["BPE-1", "BPE-2", "BPE-3", "BPE-UNROOTED", "NOT-BPE"]
    layers["BOITE"] = gpd.GeoDataFrame(
        {
            "CODE": bpe_codes,
            "TYPE": ["BPE", "BPE", "BPE", "BPE", "PBO"],
            "CODE_PTC": ["CH-1", "CH-2", "CH-3", "CH-4", "CH-1"],
            "STATUT": ["DEPLOYE"] * 5,
            "CAPACITE": [72, 72, 72, 72, 8],
        },
        geometry=[chamber_points[0], chamber_points[1], chamber_points[2], chamber_points[3], chamber_points[0]],
        crs=crs,
    )
    root_code = str(layers["SITE"].iloc[0]["CODE"])
    root_point = layers["SITE"].iloc[0].geometry
    layers["CABLE"] = gpd.GeoDataFrame(
        {
            "CODE": ["CB-1", "CB-2", "CB-3", "CB-WRONG-TYPE"],
            "ORIGINE": [root_code] * 4,
            "EXTREMITE": ["BPE-1", "BPE-2", "BPE-3", "NOT-BPE"],
            "STATUT": ["DEPLOYE"] * 4,
            "MODE_POSE": ["SOUTERRAIN"] * 4,
            "NB_FIBRE_U": [64, 0, 999, 64],
            "NB_FIBRE_D": [0, 64, 999, 0],
        },
        geometry=[LineString([root_point, point]) for point in [*chamber_points[:3], chamber_points[0]]],
        crs=crs,
    )
    return replace(source, public_layers=type(source.public_layers)(layers))


def _corridor(source=None, objective=Hca03DesignObjective.DIRECT_ATTACHMENT):
    planner_input, _, _, options = _plan(source or _carrier_layers())
    option = next(item for item in options if item.objective is objective)
    return planner_input, option, plan_hca03_corridor_alternatives(
        planner_input,
        option,
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )


def _codes(result) -> set[str]:
    return {item.code for item in result.findings}


def test_corridor_uses_only_exactly_anchored_pm_rooted_bpes() -> None:
    _, _, result = _corridor()

    assert result.report.hard_failure_codes == ()
    assert result.metrics["carrier_node_count"] == 6
    assert result.metrics["carrier_edge_count"] == 4
    assert result.metrics["carrier_component_count"] == 2
    assert result.metrics["eligible_bpe_count"] == 3
    assert {item.bpe_code for item in result.alternatives} == {"BPE-1", "BPE-2", "BPE-3"}
    assert "PUBLIC_CARRIER_GRAPH_DISCONNECTED" in _codes(result)
    assert "BPE_NOT_ROOT_REACHABLE" in _codes(result)
    assert "BPE_ENDPOINT_TYPE_INVALID" in _codes(result)


def test_corridor_ranks_three_alternatives_and_separates_access_gap() -> None:
    _, option, result = _corridor()
    pbo_ids = {
        item.candidate_id for item in option.candidate_objects if item.feature_type == "BOITE"
    }

    assert len(result.access_gaps) == len(pbo_ids) == 39
    assert len(result.alternatives) == len(pbo_ids) * 3
    for pbo_id in sorted(pbo_ids):
        alternatives = [item for item in result.alternatives if item.pbo_candidate_id == pbo_id]
        assert alternatives == sorted(
            alternatives,
            key=lambda item: (
                item.total_estimated_length_m,
                item.carrier_core_length_m,
                item.bpe_code,
            ),
        )
        assert len({item.bpe_code for item in alternatives}) == 3
        assert all(item.access_gap.geometry.geom_type == "LineString" for item in alternatives)
        assert all(item.carrier_geometry.geom_type == "LineString" for item in alternatives)
        assert all(item.evidence_complete for item in alternatives)
        assert all(item.end_to_end_complete is False for item in alternatives)
        assert all(item.construction_grade is False for item in alternatives)
        assert all(
            set(item.support_ids) <= {
                "INFRASTRUCTURE:INF-1",
                "INFRASTRUCTURE:INF-2",
                "INFRASTRUCTURE:INF-3",
            }
            for item in alternatives
        )


def test_minimal_scene_blocks_without_fabricating_a_route() -> None:
    planner_input, _, _, options = _plan(_scenario("minimal"))
    result = plan_hca03_corridor_alternatives(
        planner_input,
        options[0],
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )

    assert result.alternatives == ()
    assert result.access_gaps == ()
    assert result.report.hard_failure_codes == ("PUBLIC_CARRIER_GRAPH_MISSING",)
    assert result.metrics["construction_grade"] is False


def test_corridor_blocks_invalid_crs_and_duplicate_carrier_codes() -> None:
    source = _carrier_layers()
    layers = {name: frame.copy(deep=True) for name, frame in source.public_layers.items()}
    layers["PTECH"] = layers["PTECH"].set_crs(None, allow_override=True)
    no_crs = replace(source, public_layers=type(source.public_layers)(layers))
    _, _, missing_result = _corridor(no_crs)
    assert missing_result.report.hard_failure_codes == ("CARRIER_CRS_MISSING",)

    source = _carrier_layers()
    layers = {name: frame.copy(deep=True) for name, frame in source.public_layers.items()}
    duplicate = layers["PTECH"].iloc[[0]].copy()
    duplicate.geometry = [Point(duplicate.geometry.iloc[0].x + 1, duplicate.geometry.iloc[0].y)]
    layers["PTECH"] = gpd.GeoDataFrame(
        pd.concat([layers["PTECH"], duplicate], ignore_index=True),
        geometry="geometry",
        crs=layers["PTECH"].crs,
    )
    duplicated = replace(source, public_layers=type(source.public_layers)(layers))
    _, _, duplicate_result = _corridor(duplicated)
    assert duplicate_result.report.hard_failure_codes == ("CARRIER_NODE_CODE_DUPLICATE",)


def test_corridor_blocks_answer_leak_even_after_base_option_exists() -> None:
    planner_input, option, _ = _corridor()
    layers = {name: frame.copy(deep=True) for name, frame in planner_input.public_layers.items()}
    target_index = layers["IMB"].index[layers["IMB"]["STATUT"].eq("EN PROJET")][0]
    layers["IMB"].at[target_index, "BPE_CODE"] = "BPE-SECRET"
    leaked = replace(planner_input, public_layers=type(planner_input.public_layers)(layers))

    result = plan_hca03_corridor_alternatives(
        leaked,
        option,
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )

    assert result.alternatives == ()
    assert result.report.hard_failure_codes == ("HIDDEN_TRUTH_LEAK_DETECTED",)


def test_corridor_does_not_mutate_public_resource_layers() -> None:
    planner_input, _, _ = _corridor()
    snapshots = {
        name: planner_input.public_layers[name].copy(deep=True)
        for name in ("BOITE", "PTECH", "CABLE", "INFRASTRUCTURE")
    }
    _, _, second = _corridor()

    assert second.report.metrics["source_mutation_count"] == 0
    assert all(planner_input.public_layers[name].equals(before) for name, before in snapshots.items())

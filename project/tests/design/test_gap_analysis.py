from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from types import MappingProxyType

import geopandas as gpd
import pandas as pd
import pytest
import yaml
from shapely.geometry import LineString, Point

from cad2gis.design.gap_analysis import (
    GapAnalysisError,
    analyze_engineering_gaps,
    load_design_profile,
)
from cad2gis.design.gaps import GapKind
from cad2gis.design.input_package import (
    DesignInputManifest,
    DesignInputPackage,
    EvidenceIndex,
    FrozenInputFile,
)


LAYERS = ("SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO")


def _frame(records, crs="EPSG:32631"):
    if records:
        return gpd.GeoDataFrame(records, geometry="geometry", crs=crs)
    return gpd.GeoDataFrame(pd.DataFrame({"CODE": pd.Series(dtype="object")}),
                            geometry=gpd.GeoSeries([], crs=crs), crs=crs)


def _package(*, with_drop=False, service="B-ASSIGNED", service_status="CONFIRMED_SERVICE_RELATION",
             output_crs="EPSG:32631", crs_status="SOURCE_CONFIRMED"):
    layers = {name: _frame([]) for name in LAYERS}
    layers["SITE"] = _frame([
        {"CODE": "S-1", "HANDLE": "HS1", "geometry": Point(0, 0)},
    ])
    layers["BOITE"] = _frame([
        {"CODE": "B-ASSIGNED", "HANDLE": "HB1", "geometry": Point(0, 0)},
        {"CODE": "B-NEAREST", "HANDLE": "HB2", "geometry": Point(9, 0)},
    ])
    layers["IMB"] = _frame([
        {
            "CODE": "I-1",
            "HANDLE": "HI1",
            "BPE_CODE": service,
            "BPE_CODE_STATUS": service_status,
            "SERVICE_RELATION_STATUS": "UNIQUE_CANDIDATE",
            "geometry": Point(10, 0),
        },
    ])
    cables = [
        {
            "CODE": "C-1",
            "HANDLE": "HC1",
            "TYPE_CABLE": "DISTRIBUTION",
            "ORIGINE": "S-1",
            "EXTREMITE": "B-ASSIGNED",
            "TOPOLOGY_STATUS": "PARTIAL",
            "DELIVERY_STATUS": "CONFIRMED",
            "SEMANTIC_STATUS": "SOURCE_CONFIRMED",
            "geometry": LineString([(0, 0), (0, 1)]),
        }
    ]
    if with_drop:
        cables.append({
            "CODE": "D-1",
            "HANDLE": "HD1",
            "TYPE_CABLE": "DROP",
            "ORIGINE": "B-ASSIGNED",
            "EXTREMITE": "I-1",
            "TOPOLOGY_STATUS": "SNAPPED",
            "DELIVERY_STATUS": "CONFIRMED",
            "SEMANTIC_STATUS": "SOURCE_CONFIRMED",
            "geometry": LineString([(0, 0), (10, 0)]),
        })
    layers["CABLE"] = _frame(cables)
    counts = {name: len(frame) for name, frame in layers.items()}
    manifest = DesignInputManifest(
        path=Path("design_input_manifest.json"),
        manifest_schema_version="1.0",
        freeze_status="PROVISIONAL",
        conversion_run_id="input-v1",
        rule_version="conversion-rules-v1",
        project_profile="synthetic",
        output_crs=output_crs,
        crs_status=crs_status,
        layer_counts=MappingProxyType(counts),
        absence_reasons=MappingProxyType({name: "NOT_PRESENT_IN_SOURCE" for name, count in counts.items() if not count}),
        evidence_package_ref=(),
        unresolved_items=(),
        files=(FrozenInputFile(
            role="GPKG", reference="facts.gpkg", path=Path("facts.gpkg"),
            sha256="A" * 64, size_bytes=1,
        ),),
        raw=MappingProxyType({}),
        extensions=MappingProxyType({}),
    )
    return DesignInputPackage(
        manifest=manifest,
        layers=layers,
        relations=(),
        evidence_index=EvidenceIndex(
            by_role=MappingProxyType({}), by_reference=MappingProxyType({})
        ),
        issues=(),
    )


@pytest.fixture
def profile():
    return load_design_profile()


def _of_kind(inventory, kind):
    expected = GapKind(kind)
    return [gap for gap in inventory.gaps if gap.kind is expected]


def test_analysis_flags_partial_cable_as_review_not_error(profile):
    inventory = analyze_engineering_gaps(_package(), profile)
    gaps = _of_kind(inventory, "SUSPECT_CABLE")

    assert len(gaps) == 1
    gap = gaps[0]
    assert gap.object_ids == ("CABLE:C-1",)
    assert gap.metrics["observed_statuses"] == {"TOPOLOGY_STATUS": "PARTIAL"}
    assert gap.severity.value == "REVIEW"
    assert gap.summary == "Cable has explicit indicators requiring engineering review."
    assert gap.allowed_actions == ("CONFIRMED_VALID", "EXCLUDED", "NEEDS_INFORMATION")


def test_analysis_uses_explicit_service_boite_and_does_not_choose_nearest(profile):
    inventory = analyze_engineering_gaps(_package(), profile)
    gaps = _of_kind(inventory, "UNCONNECTED_PREMISE")

    assert len(gaps) == 1
    gap = gaps[0]
    assert gap.object_ids == ("BOITE:B-ASSIGNED", "IMB:I-1")
    assert gap.metrics["service_boite_code"] == "B-ASSIGNED"
    assert gap.metrics["explicit_drop_count"] == 0
    assert gap.allowed_actions == ("GENERATE_DROP", "NEEDS_INFORMATION")


def test_existing_explicit_drop_suppresses_unconnected_gap(profile):
    inventory = analyze_engineering_gaps(_package(with_drop=True), profile)

    assert _of_kind(inventory, "UNCONNECTED_PREMISE") == []
    assert inventory.counts == {"SUSPECT_CABLE": 1}


@pytest.mark.parametrize(
    "service,status,reason",
    [
        (None, "CONFIRMED_SERVICE_RELATION", "SERVICE_BOITE_REFERENCE"),
        ("UNKNOWN", "CONFIRMED_SERVICE_RELATION", "SERVICE_BOITE_OBJECT"),
        ("B-ASSIGNED", "AMBIGUOUS", "UNIQUE_SERVICE_RELATION"),
    ],
)
def test_unresolved_service_relation_is_blocked_not_guessed(profile, service, status, reason):
    inventory = analyze_engineering_gaps(
        _package(service=service, service_status=status), profile
    )
    gaps = _of_kind(inventory, "UNRESOLVED_SERVICE_RELATION")

    assert len(gaps) == 1
    assert gaps[0].object_ids == ("IMB:I-1",)
    assert gaps[0].blocking_inputs == (reason,)
    assert gaps[0].allowed_actions == ("NEEDS_INFORMATION",)
    assert _of_kind(inventory, "UNCONNECTED_PREMISE") == []


def test_unknown_spatial_status_adds_one_input_evidence_gap(profile):
    inventory = analyze_engineering_gaps(
        _package(output_crs=None, crs_status="UNVERIFIED"), profile
    )
    gaps = _of_kind(inventory, "INPUT_EVIDENCE_GAP")

    assert inventory.spatial_status.value == "RELATIVE_SPACE"
    assert len(gaps) == 1
    assert gaps[0].object_ids == ("INPUT:CRS",)
    assert gaps[0].blocking_inputs == ("CONFIRMED_OUTPUT_CRS",)


def test_analysis_is_deterministic_and_does_not_mutate_frames(profile):
    package = _package(with_drop=True)
    before = {name: frame.to_json() for name, frame in package.layers.items()}
    first = analyze_engineering_gaps(package, profile)
    assert before == {name: frame.to_json() for name, frame in package.layers.items()}
    package.layers["CABLE"].sort_values("CODE", ascending=False, inplace=True)
    second = analyze_engineering_gaps(package, profile)

    assert first.to_record() == second.to_record()


def test_duplicate_business_code_is_not_resolved_by_distance(profile):
    package = _package()
    duplicate = package.layers["BOITE"].iloc[[0]].copy()
    duplicate.geometry = [Point(10, 0)]
    package.layers["BOITE"] = gpd.GeoDataFrame(
        pd.concat([package.layers["BOITE"], duplicate], ignore_index=True),
        geometry="geometry", crs=package.layers["BOITE"].crs,
    )

    inventory = analyze_engineering_gaps(package, profile)
    gap = _of_kind(inventory, "UNRESOLVED_SERVICE_RELATION")[0]
    assert gap.blocking_inputs == ("UNIQUE_SERVICE_RELATION",)


def test_profile_loader_merges_drawing_overlay_without_mutating_base(tmp_path):
    overlay = tmp_path / "overlay.yaml"
    overlay.write_text(
        "schema_version: '1.0'\n"
        "name: test-overlay\n"
        "rule_version: DESIGN-GAPS-TEST-1\n"
        "suspect_cable:\n"
        "  status_values:\n"
        "    TOPOLOGY_STATUS: [PARTIAL, CUSTOM_REVIEW]\n",
        encoding="utf-8",
    )
    base = load_design_profile()
    merged = load_design_profile(overlay)

    assert base["name"] == "base"
    assert merged["name"] == "test-overlay"
    assert merged["rule_version"] == "DESIGN-GAPS-TEST-1"
    assert merged["drop_connection"]["service_reference_fields"] == ["BPE_CODE"]
    assert "CUSTOM_REVIEW" in merged["suspect_cable"]["status_values"]["TOPOLOGY_STATUS"]


def test_profile_loader_rejects_unknown_schema(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text("schema_version: '999'\nname: bad\nrule_version: bad\n", encoding="utf-8")
    with pytest.raises(GapAnalysisError, match="schema_version"):
        load_design_profile(path)


def test_inventory_binds_normalized_profile_content_not_only_rule_version(profile):
    first = analyze_engineering_gaps(_package(), profile)
    changed = deepcopy(profile)
    changed["capacity"]["available_port_fields"] = ["OTHER_PORT_FIELD"]
    second = analyze_engineering_gaps(_package(), changed)

    assert len(first.profile_digest) == 64
    assert len(second.profile_digest) == 64
    assert first.profile_digest != second.profile_digest
    assert first.business_digest != second.business_digest


@pytest.mark.parametrize(
    "scope",
    [
        {"reviewed_drawing_sha256": "A" * 64},
        {
            "reviewed_drawing_sha256": "not-a-digest",
            "review_status": "REVIEWED_FOR_DESIGN",
            "reviewed_decisions": ["decision"],
        },
    ],
)
def test_profile_loader_rejects_incomplete_or_invalid_source_scope(tmp_path, scope):
    path = tmp_path / "bad-scope.yaml"
    path.write_text(
        yaml.safe_dump({
            "schema_version": "1.0",
            "name": "bad-scope",
            "rule_version": "rules-v1",
            "source_scope": scope,
        }),
        encoding="utf-8",
    )

    with pytest.raises(GapAnalysisError, match="source_scope"):
        load_design_profile(path)

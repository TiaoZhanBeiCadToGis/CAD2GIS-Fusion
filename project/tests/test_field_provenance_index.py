"""Provenance collection must not rehash every feature for every event."""
from __future__ import annotations

import json

import pytest
from shapely.geometry import LineString, Point, Polygon

from cad2gis import project_profile
from fusion_test_helpers import feature


@pytest.mark.parametrize("reverse", [False, True])
def test_provenance_preserves_all_event_order_with_linear_key_work(monkeypatch, reverse):
    objects = []
    for i in range(12):
        for layer, geometry in (
            ("SITE", Point(i, 0)),
            ("CABLE", LineString([(i, 0), (i + 1, 0)])),
            ("ZPM", Polygon([(i, 0), (i + 1, 0), (i, 1)])),
        ):
            # Repeated handles across layers and source files are distinct;
            # absent handles use their original geometry as the identity.
            obj = feature(layer, "" if i == 0 else str(i % 3), geometry)
            obj.source_file = f"drawing-{i // 3}.dxf"
            objects.append(obj)
    if reverse:
        objects.reverse()
    original = project_profile.stable_feature_key
    calls = []

    def tracked(obj):
        calls.append(obj)
        return original(obj)

    monkeypatch.setattr(project_profile, "stable_feature_key", tracked)
    _, report = project_profile.apply_project_profile(objects, None, {}, None)
    assert len(report["events"]) > len(objects) * 2
    for obj in objects:
        expected = [event for event in report["events"] if event["stable_key"] == original(obj)]
        assert json.loads(obj.fixed_props["FIELD_PROVENANCE"]) == expected
    # Include all normal code/geometry/audit writers, not only collection.
    # This algorithmic bound is deterministic and avoids wall-time assertions.
    assert len(calls) < len(objects) * 20

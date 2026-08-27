# -*- coding: utf-8 -*-
"""FLEX-A design-delivery fixtures.

这些夹具只描述测试边界，不依赖尚未冻结的 ``cad2gis.design`` 模型。
因此它们使用 JSON 可序列化的字典和 GeoJSON 几何，后续 DEV-B 冻结
输入/输出契约后，可以在测试中转换成正式模型。

夹具中的标识、几何和参数均为合成测试数据，不代表任何真实项目、CRS、
容量、设备编号或业务边界。
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Callable

import pytest


# 这是方案约定的八个交付图层名称，不是某个项目的实际图层统计。
DESIGN_LAYER_NAMES = (
    "SITE",
    "BOITE",
    "PTECH",
    "IMB",
    "CABLE",
    "INFRASTRUCTURE",
    "ZPM",
    "ZNRO",
)


def _point(x: float, y: float) -> dict[str, Any]:
    return {"type": "Point", "coordinates": [x, y]}


def _polygon(shell: list[list[float]]) -> dict[str, Any]:
    return {"type": "Polygon", "coordinates": [shell]}


def _base_package(
    *,
    layer_payloads: dict[str, list[dict[str, Any]]] | None = None,
    missing_layers: tuple[str, ...] = (),
    absence_reasons: dict[str, str] | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a minimal, deliberately non-production design package."""

    layer_payloads = layer_payloads or {}
    absent = set(missing_layers)
    layers = {
        layer: deepcopy(layer_payloads.get(layer, []))
        for layer in DESIGN_LAYER_NAMES
        if layer not in absent
    }

    return {
        "test_only": True,
        "layers": layers,
        "absence_reasons": deepcopy(absence_reasons or {}),
        "run_manifest": {
            "conversion_run_id": None,
            "source_sha256": None,
            "rule_version": None,
            "profile": None,
            "crs": None,
        },
        "metadata": deepcopy(metadata or {}),
    }


@pytest.fixture
def design_layer_names() -> tuple[str, ...]:
    """Return the ordered eight-layer contract used by design tests."""

    return DESIGN_LAYER_NAMES


@pytest.fixture
def make_design_package() -> Callable[..., dict[str, Any]]:
    """Return a factory for small JSON-like design packages.

    The factory is intentionally permissive: tests for missing fields and
    invalid deliveries must be able to construct incomplete packages.
    """

    return _base_package


@pytest.fixture
def empty_layer_package(make_design_package: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    """All eight layer keys are retained even when no feature is promoted.

    ``NOT_PRESENT_IN_SOURCE`` is a test-case reason only. It must not be read
    as a fact about a real CAD drawing.
    """

    return make_design_package(
        absence_reasons={
            layer: "NOT_PRESENT_IN_SOURCE" for layer in DESIGN_LAYER_NAMES
        },
        metadata={"case": "empty-layer-retention"},
    )


@pytest.fixture
def missing_layer_package(make_design_package: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    """A package with one required layer key omitted."""

    missing_layer = "ZNRO"
    package = make_design_package(
        missing_layers=(missing_layer,),
        metadata={"case": "missing-layer", "missing_layer": missing_layer},
    )
    return package


@pytest.fixture
def invalid_geometry_package(make_design_package: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    """A package containing a LineString with too few coordinates."""

    feature = {
        "feature_type": "CABLE",
        "source_objects": ["TEST-SOURCE-INVALID-GEOMETRY"],
        "generation_rule": "fixture:invalid-geometry",
        "design_status": "CANDIDATE",
        "geometry": {"type": "LineString", "coordinates": [[0.0, 0.0]]},
    }
    return make_design_package(
        layer_payloads={"CABLE": [feature]},
        metadata={"case": "invalid-geometry"},
    )


@pytest.fixture
def fdt_seven_port_package(make_design_package: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    """A synthetic BOITE/FDT footprint retaining exactly seven source ports."""

    footprint = _polygon(
        [[0.0, 0.0], [10.0, 0.0], [10.0, 6.0], [0.0, 6.0], [0.0, 0.0]]
    )
    port_coordinates = (
        (1.0, 1.0),
        (3.0, 1.0),
        (5.0, 1.0),
        (7.0, 1.0),
        (9.0, 1.0),
        (5.0, 3.0),
        (5.0, 5.0),
    )
    ports = [
        {
            "source_object": f"TEST-SOURCE-PORT-{index:02d}",
            "geometry": _point(x, y),
        }
        for index, (x, y) in enumerate(port_coordinates, start=1)
    ]
    fdt = {
        "feature_type": "FDT",
        "source_objects": ["TEST-SOURCE-FDT-FOOTPRINT"],
        "generation_rule": "fixture:fdt-seven-port",
        "design_status": "CANDIDATE",
        "original_geometry": footprint,
        "proposed_geometry": footprint,
        "ports": ports,
    }
    return make_design_package(
        layer_payloads={"BOITE": [fdt]},
        metadata={"case": "fdt-seven-port", "port_count": len(ports)},
    )


@pytest.fixture
def missing_parameter_package(make_design_package: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    """A candidate whose required design parameters are explicitly unknown."""

    candidate = {
        "candidate_id": "TEST-CANDIDATE-MISSING-PARAMETER",
        "feature_type": "CABLE",
        "source_objects": ["TEST-SOURCE-MISSING-PARAMETER"],
        "generation_rule": "fixture:missing-parameter",
        "design_status": "NEEDS_INFORMATION",
        "constraint_result": "UNKNOWN",
        "original_geometry": None,
        "proposed_geometry": None,
    }
    return make_design_package(
        layer_payloads={"CABLE": [candidate]},
        metadata={
            "case": "missing-parameter",
            "parameters": {
                "crs": None,
                "capacity": None,
                "cable_role": None,
            },
        },
    )

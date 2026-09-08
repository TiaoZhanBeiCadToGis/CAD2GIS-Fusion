# -*- coding: utf-8 -*-
"""Regression checks for the FLEX-A-1 test boundary fixtures."""

from __future__ import annotations


def test_empty_layer_package_retains_all_eight_layer_keys(
    empty_layer_package, design_layer_names
):
    assert tuple(empty_layer_package["layers"]) == design_layer_names
    assert all(features == [] for features in empty_layer_package["layers"].values())
    assert set(empty_layer_package["absence_reasons"]) == set(design_layer_names)


def test_missing_layer_package_is_explicitly_incomplete(
    missing_layer_package, design_layer_names
):
    missing_layer = missing_layer_package["metadata"]["missing_layer"]
    assert missing_layer in design_layer_names
    assert missing_layer not in missing_layer_package["layers"]
    assert set(missing_layer_package["layers"]) == set(design_layer_names) - {
        missing_layer
    }


def test_invalid_geometry_fixture_has_a_detectable_failure_signal(
    invalid_geometry_package
):
    feature = invalid_geometry_package["layers"]["CABLE"][0]
    geometry = feature["geometry"]
    assert geometry["type"] == "LineString"
    assert len(geometry["coordinates"]) < 2


def test_fdt_fixture_preserves_footprint_and_seven_source_ports(
    fdt_seven_port_package
):
    feature = fdt_seven_port_package["layers"]["BOITE"][0]
    assert feature["feature_type"] == "FDT"
    assert feature["original_geometry"] == feature["proposed_geometry"]
    assert feature["original_geometry"]["type"] == "Polygon"
    assert len(feature["ports"]) == 7
    assert len({port["source_object"] for port in feature["ports"]}) == 7


def test_missing_parameter_fixture_uses_nulls_and_needs_information(
    missing_parameter_package
):
    candidate = missing_parameter_package["layers"]["CABLE"][0]
    parameters = missing_parameter_package["metadata"]["parameters"]
    assert candidate["design_status"] == "NEEDS_INFORMATION"
    assert candidate["constraint_result"] == "UNKNOWN"
    assert all(value is None for value in parameters.values())

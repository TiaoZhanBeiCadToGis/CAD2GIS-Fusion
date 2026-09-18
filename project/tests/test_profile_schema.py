"""Family files are grammars, never an arbitrary configuration overlay."""
from pathlib import Path
import copy

import pytest
import yaml

from cad2gis.profile_schema import validate_family


def _family():
    return yaml.safe_load((Path(__file__).parents[1] / "config/profile_families/homepass_fat.yaml").read_text(encoding="utf-8"))


def _set(data, path, value):
    node = data["settings"]
    for key in path[:-1]:
        node = node.setdefault(key, {})
    node[path[-1]] = value


@pytest.mark.parametrize("name", ["homepass_fat", "building_access"])
def test_checked_in_family_grammars_are_valid(name):
    data = yaml.safe_load((Path(__file__).parents[1] / f"config/profile_families/{name}.yaml").read_text(encoding="utf-8"))
    before = copy.deepcopy(data)
    assert validate_family(data) == before
    assert data == before


@pytest.mark.parametrize("path,value", [
    (("source_epsg",), 4326),
    (("llm_api_key",), "injected"),
    (("semantic_profile_recipe",), {"family": "elsewhere"}),
    (("telecom_delivery", "cable_delivery", "root_bindings"), {"A": "ROOT"}),
    (("telecom_delivery", "evidence_inference", "homepass", "residential"), {"NB_LOC_RES": 1}),
    (("telecom_delivery", "status_inference", "enabled"), True),
    (("capabilities", "carrier_network", "mystery"), {}),
    (("drawing_profiles", "indonesia", "business_paper_layouts"), ["ROOT-01"]),
    (("drawing_profiles", "morocco"), {}),
    (("capabilities", "rooted_optical_network", "identifier_normalization", "generate_standard_codes"), True),
])
def test_arbitrary_config_paths_and_generated_codes_rejected(path, value):
    data = _family()
    _set(data, path, value)
    with pytest.raises(ValueError):
        validate_family(data)


@pytest.mark.parametrize("value", ["false", "true", 0, 1, None, [], {}])
def test_authorization_requires_actual_boolean(value):
    data = _family()
    _set(data, ("capabilities", "carrier_network", "authorized"), value)
    with pytest.raises(ValueError):
        validate_family(data)


@pytest.mark.parametrize("field,value", [("CODE", "FOREIGN"), ("CAPACITE", 48), ("PROPRIETAIRE", "Operator"), ("TYPE", "UNAPPROVED"), ("TOPOLOGY_ROLE", {"source_epsg": 4326})])
def test_semantic_rule_attributes_cannot_inject_facts(field, value):
    data = _family()
    data["settings"]["capabilities"]["carrier_network"]["semantic_rules"][0]["attributes"][field] = value
    with pytest.raises(ValueError):
        validate_family(data)


@pytest.mark.parametrize("mutation", ["rule_unknown_key", "bad_target_pair", "list_not_string", "invalid_regex", "metadata_fact", "wrong_dialect", "bad_schema", "unknown_root", "non_mapping_settings"])
def test_nested_schemas_and_family_identity_are_checked(mutation):
    data = _family()
    if mutation == "rule_unknown_key":
        data["settings"]["capabilities"]["carrier_network"]["semantic_rules"][0]["project_code"] = "X"
    elif mutation == "bad_target_pair":
        data["settings"]["drawing_profiles"]["indonesia"]["confirmed_layer_rules"][0]["target_name"] = "SITE"
    elif mutation == "list_not_string":
        data["settings"]["capabilities"]["carrier_network"]["source_layers"] = [{"source_epsg": 4326}]
    elif mutation == "invalid_regex":
        data["settings"]["capabilities"]["homepass_area_service"]["service_device_patterns"] = ["("]
    elif mutation == "metadata_fact":
        data["project_facts"] = "../facts.yaml"
    elif mutation == "wrong_dialect":
        data["dialect"] = "morocco"
    elif mutation == "bad_schema":
        data["schema_version"] = True
    elif mutation == "unknown_root":
        data["settings"]["evidence_inference"] = {"address_hierarchy": {"order": ["REGION"]}}
    else:
        data["settings"] = []
    with pytest.raises(ValueError):
        validate_family(data)


def test_flattened_path_key_is_not_a_legal_nested_settings_object():
    data = _family()
    data["settings"]["capability_planning.execute_plan"] = True
    with pytest.raises(ValueError):
        validate_family(data)

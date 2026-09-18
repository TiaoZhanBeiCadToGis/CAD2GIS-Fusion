"""Independent loader isolation/security controls, without converting drawings."""
from pathlib import Path
import copy
import hashlib
import json
import shutil

import pytest
import yaml
from shapely.geometry import LineString, Point, Polygon

from cad2gis.config import AppConfig
from cad2gis.exceptions import ConfigError
from cad2gis.models import CADPrimitive
from cad2gis.profile_layers import resolve_parsed_config
from cad2gis.reviewed_profiles import resolve_config


def _evidence(family):
    if family == "building_access":
        return [
            CADPrimitive("B", "LWPOLYLINE", "outline", Polygon([(0, 0), (8, 0), (8, 8), (0, 8)])),
            CADPrimitive("P", "INSERT", "Slimbox", Point(4, 4)),
            CADPrimitive("C", "LINE", "MICRO CABLE 12FO", LineString([(0, 4), (4, 4)])),
        ], [CADPrimitive("L", "TEXT", "LABEL", Point(2, 2), text_content="Imm 003")]
    return [
        CADPrimitive("A", "LWPOLYLINE", "FAT AREA FDT 9", Polygon([(0, 0), (8, 0), (8, 8), (0, 8)])),
        CADPrimitive("F", "INSERT", "FAT DWG", Point(4, 4)),
        CADPrimitive("C", "LINE", "FO 24 CORE", LineString([(0, 4), (4, 4)])),
        CADPrimitive("P", "INSERT", "NEW POLE", Point(4, 4)),
    ], [CADPrimitive("L", "TEXT", "Home Number", Point(2, 2), text_content="003")]


@pytest.fixture
def corpus(tmp_path):
    source_root = Path(__file__).parents[1] / "config"
    config_root = tmp_path / "config"
    config_root.mkdir()
    shutil.copy2(source_root / "default_config.yaml", config_root / "default_config.yaml")
    for directory in ("profile_families", "semantic_profiles", "project_facts"):
        shutil.copytree(source_root / directory, config_root / directory)
    registry = []
    sources = {}
    for name, family in (("aga_alb_tr2", "building_access"), ("gorontalo_dmph", "homepass_fat")):
        source = tmp_path / f"{name}.dwg"
        source.write_bytes(f"Synthetic immutable source fixture {name}".encode())
        digest = hashlib.sha256(source.read_bytes()).hexdigest().upper()
        fact_path = config_root / "project_facts" / f"{name}.yaml"
        facts = yaml.safe_load(fact_path.read_text(encoding="utf-8"))
        facts["source_sha256"] = digest
        fact_path.write_text(yaml.safe_dump(facts, sort_keys=False), encoding="utf-8")
        registry.append({"name": name, "sha256": digest, "profile": f"semantic_profiles/{name}.yaml"})
        sources[family] = source
    (config_root / "reviewed_drawings.json").write_text(json.dumps({"schema_version": 1, "drawings": registry}), encoding="utf-8")
    return config_root, sources


def _resolve(config, source, family=None):
    primitives, annotations = _evidence(family) if family else ([], [])
    return resolve_parsed_config(resolve_config(config, source), source, primitives, annotations)


def _assert_no_facts(config):
    delivery = config.get("telecom_delivery")
    assert not delivery.get("region_code")
    assert not delivery.get("homepass_code_prefix")
    # A source-matched support classification is a reusable family rule.
    # Arbitrary overrides remain rejected by the closed family schema.
    if delivery.get("class_overrides"):
        assert set(delivery["class_overrides"]) == {"SLING_WIRE"}
        assert delivery["class_overrides"]["SLING_WIRE"]["target_layer"] == "INFRASTRUCTURE"
    assert not delivery.get("cable_delivery", {}).get("project_code")
    assert not delivery.get("infrastructure_delivery", {}).get("enabled")
    assert not delivery.get("cable_delivery", {}).get("root_bindings")
    assert not delivery.get("auxiliary_enrichment", {}).get("defaults")
    assert not delivery.get("status_inference", {}).get("design_default")
    assert not delivery.get("homepass_allow_ordered_open_area_closure")
    assert not delivery.get("promote_validated_service_zones")
    assert not delivery.get("complete_service_zone_pair")
    assert not delivery.get("assign_internal_zone_region_codes")
    assert config.source_epsg is None and config.target_epsg is None


def test_one_base_config_known_a_unknown_known_b_known_a_isolated(corpus, tmp_path):
    config_root, sources = corpus
    base = AppConfig(str(config_root)).load()
    before = copy.deepcopy(base._raw)
    unknown = tmp_path / "Gorontalo.dwg"
    unknown.write_bytes(b"new project")
    first = _resolve(base, sources["building_access"], "building_access")
    middle = _resolve(base, unknown)
    second = _resolve(base, sources["homepass_fat"], "homepass_fat")
    again = _resolve(base, sources["building_access"], "building_access")
    assert first.get("telecom_delivery")["region_code"] == "AGA-ALB"
    assert second.get("telecom_delivery")["region_code"] == "IDN-GOR"
    assert first._raw == again._raw
    assert base._raw == before
    _assert_no_facts(middle)
    second._raw["telecom_delivery"]["region_code"] = "MUTATED"
    assert first.get("telecom_delivery")["region_code"] == "AGA-ALB"
    assert base._raw == before


def test_bytecopy_rename_matches_but_edited_bytes_lose_facts(corpus, tmp_path):
    config_root, sources = corpus
    base = AppConfig(str(config_root)).load()
    renamed = tmp_path / "Different country and project name.dwg"
    shutil.copy2(sources["homepass_fat"], renamed)
    accepted = _resolve(base, renamed, "homepass_fat")
    assert accepted.get("profile_resolution")["project_facts"]["status"] == "APPLIED"
    renamed.write_bytes(renamed.read_bytes() + b"resaved metadata")
    rejected = _resolve(base, renamed, "homepass_fat")
    assert rejected.get("profile_resolution")["selected_family"] == "homepass_fat"
    _assert_no_facts(rejected)


@pytest.mark.parametrize("key", ["llm_api_key", "llm_provider", "semantic_profile_recipe", "profile_family_autoload", "reviewed_drawing_autoload", "profile_resolution"])
def test_hash_authorized_facts_still_cannot_inject_runtime_controls(corpus, key):
    config_root, sources = corpus
    path = config_root / "project_facts/gorontalo_dmph.yaml"
    facts = yaml.safe_load(path.read_text(encoding="utf-8"))
    facts["settings"][key] = "injected"
    path.write_text(yaml.safe_dump(facts), encoding="utf-8")
    base = AppConfig(str(config_root)).load()
    with pytest.raises(ValueError, match="loader or runtime controls"):
        _resolve(base, sources["homepass_fat"], "homepass_fat")
    _assert_no_facts(base)


def test_explicit_recipe_cannot_bypass_facts_disabled(corpus):
    config_root, sources = corpus
    base = AppConfig(str(config_root)).load()
    base.apply_semantic_profile(config_root / "semantic_profiles/gorontalo_dmph.yaml")
    base._raw["reviewed_drawing_autoload"] = False
    effective = _resolve(base, sources["homepass_fat"], "homepass_fat")
    assert effective.get("profile_resolution")["project_facts"]["status"] == "DISABLED"
    assert effective.get("profile_resolution")["selected_family"] == "homepass_fat"
    _assert_no_facts(effective)


def test_family_only_composition_on_unknown_input_has_no_facts(corpus, tmp_path):
    config_root, _ = corpus
    recipe = config_root / "semantic_profiles/family_only.yaml"
    recipe.write_text("schema_version: 2\nkind: composition\nfamily: ../profile_families/homepass_fat.yaml\n", encoding="utf-8")
    source = tmp_path / "unknown.dxf"
    source.write_text("new source")
    base = AppConfig(str(config_root)).load().apply_semantic_profile(recipe)
    effective = _resolve(base, source, "homepass_fat")
    assert effective.get("profile_resolution")["merge_order"] == ["core", "family"]
    assert effective.get("telecom_delivery")["service_resolution_strategy"] == "homepass_fat_area"
    _assert_no_facts(effective)


@pytest.mark.parametrize("linked_key", ["family", "project_facts"])
def test_missing_linked_file_reports_the_actual_filename(corpus, linked_key):
    config_root, sources = corpus
    recipe = config_root / "semantic_profiles/gorontalo_dmph.yaml"
    data = yaml.safe_load(recipe.read_text(encoding="utf-8"))
    data[linked_key] = "missing_profile.yaml"
    recipe.write_text(yaml.safe_dump(data), encoding="utf-8")
    base = AppConfig(str(config_root)).load().apply_semantic_profile(recipe)
    with pytest.raises(FileNotFoundError, match="missing_profile.yaml"):
        _resolve(base, sources["homepass_fat"], "homepass_fat")


def test_missing_top_level_profile_has_clear_config_error(tmp_path):
    with pytest.raises(ConfigError, match="absent.yaml"):
        AppConfig().load().apply_semantic_profile(tmp_path / "absent.yaml")


def test_non_mapping_linked_profile_rejected_before_overlay(corpus):
    config_root, sources = corpus
    (config_root / "project_facts/gorontalo_dmph.yaml").write_text("- not\n- a mapping\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Profile must contain a mapping"):
        _resolve(AppConfig(str(config_root)).load(), sources["homepass_fat"], "homepass_fat")


@pytest.mark.parametrize("parsed_directly", [False, True])
def test_reusing_effective_config_revokes_old_project_facts(corpus, tmp_path, parsed_directly):
    config_root, sources = corpus
    original = _resolve(AppConfig(str(config_root)).load(), sources["homepass_fat"], "homepass_fat")
    unknown = tmp_path / "new_project.dxf"
    unknown.write_bytes(b"different source")
    if parsed_directly:
        current = resolve_parsed_config(original, unknown, *_evidence("homepass_fat"))
    else:
        current = _resolve(original, unknown, "homepass_fat")
    _assert_no_facts(current)
    other = _resolve(current, sources["building_access"], "building_access")
    assert other.get("telecom_delivery")["region_code"] == "AGA-ALB"
    assert not other.get("telecom_delivery").get("cable_delivery", {}).get("root_bindings")
    again = _resolve(other, sources["homepass_fat"], "homepass_fat")
    assert again._raw == original._raw


@pytest.mark.parametrize("legacy_first", [True, False])
def test_replacing_profile_request_cannot_leave_legacy_facts_or_recipe(corpus, tmp_path, legacy_first):
    config_root, _ = corpus
    legacy = config_root / "semantic_profiles/legacy.yaml"
    legacy.write_text("telecom_delivery:\n  region_code: LEAK\n  cable_delivery:\n    root_bindings: {ALIEN: FDT-99}\n", encoding="utf-8")
    composition = config_root / "semantic_profiles/gorontalo_dmph.yaml"
    base = AppConfig(str(config_root)).load()
    for request in ([legacy, composition] if legacy_first else [composition, legacy]):
        base.apply_semantic_profile(request)
        _assert_no_facts(base)
    source = tmp_path / "new.dxf"
    source.write_bytes(b"unseen")
    if legacy_first:
        _assert_no_facts(_resolve(base, source, "homepass_fat"))
    else:
        assert not base.get("semantic_profile_recipe")
        with pytest.raises(ValueError, match="exact source SHA256"):
            _resolve(base, source, "homepass_fat")


def test_reused_effective_config_retains_runtime_switches_and_explicit_crs(corpus):
    config_root, sources = corpus
    config = _resolve(AppConfig(str(config_root)).load(), sources["homepass_fat"], "homepass_fat")
    config._raw.update(reviewed_drawing_autoload=False, profile_family_autoload=False,
                       review_workbench_enabled=True, source_epsg=3857, source_epsg_explicit=True)
    result = _resolve(config, sources["homepass_fat"], "homepass_fat")
    assert not result.get("telecom_delivery").get("region_code")
    assert result.get("profile_resolution")["selected_family"] is None
    assert result.source_epsg == 3857
    assert result.get("review_workbench_enabled") is True


def test_request_replacement_and_reload_revoke_effective_facts(corpus, tmp_path):
    config_root, sources = corpus
    config = _resolve(AppConfig(str(config_root)).load(), sources["homepass_fat"], "homepass_fat")
    config.apply_semantic_profile(config_root / "semantic_profiles/aga_alb_tr2.yaml")
    _assert_no_facts(config)
    other = _resolve(config, sources["building_access"], "building_access")
    assert other.get("telecom_delivery")["region_code"] == "AGA-ALB"
    other.load()
    assert not other.get("semantic_profile_source")
    unknown = tmp_path / "unknown.dwg"
    unknown.write_bytes(b"unknown")
    _assert_no_facts(_resolve(other, unknown, "homepass_fat"))

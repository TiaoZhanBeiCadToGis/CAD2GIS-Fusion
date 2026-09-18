"""Acceptance protection: renamed known sources match, other files stay generic."""
import hashlib
import json
from pathlib import Path

from cad2gis.config import AppConfig
from cad2gis.reviewed_profiles import drawing_profile, resolve_config
from cad2gis.local_models import installation_help
from cad2gis.profile_layers import resolve_parsed_config


def test_match_uses_bytes_and_never_filename_or_country(tmp_path):
    source = tmp_path / "renamed.dwg"
    source.write_bytes(b"frozen drawing")
    (tmp_path / "profile.yaml").write_text("telecom_delivery:\n  region_code: REVIEWED\n")
    (tmp_path / "reviewed_drawings.json").write_text(json.dumps({"drawings": [{
        "name": "reviewed", "sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "profile": "profile.yaml",
    }]}))
    assert drawing_profile(source, tmp_path)["match"] == "exact_source_sha256"
    config = AppConfig().load()
    config._config_dir = tmp_path
    resolved = resolve_config(config, source)
    assert resolved.get("telecom_delivery")["region_code"] == "REVIEWED"
    parsed = resolve_parsed_config(resolved, source, [], [])
    trace = parsed.get("profile_resolution")
    assert trace["project_facts"]["status"] == "APPLIED"
    assert trace["project_facts"]["format"] == "legacy_registry_overlay"
    assert trace["merge_order"] == ["core", "project_facts"]
    assert trace["layers"][-1]["file"] == "profile.yaml"
    assert not config.get("semantic_profile_source")
    source.write_bytes(b"changed drawing")
    assert drawing_profile(source, tmp_path) is None
    assert not resolve_config(config, source).get("semantic_profile_source")


def test_unknown_region_cannot_generate_unspecified_codes():
    from cad2gis.network_postprocessor import normalize_telecom_identifiers
    from cad2gis.models import GISFeature
    from shapely.geometry import Point
    # Use the domain object's actual constructor rather than host mock results.
    feature = GISFeature(handle="X", feature_type="Point", standard_code="4103011", geometry=Point(0, 0),
                         fixed_props={"TYPE": "FAT", "CODE": "PB12"})
    normalize_telecom_identifiers([feature], [], "")
    assert "UNSPECIFIED" not in str(feature.fixed_props)
    assert not str(feature.fixed_props.get("CODE", "")).startswith("PBO--")


def test_install_help_uses_public_runtime_and_validated_model():
    import pytest
    assert installation_help("qwen3:4b")["command"] == "ollama pull qwen3:4b"
    with pytest.raises(ValueError):
        installation_help("anything; rm")


def test_upload_preserves_basename_without_path_traversal():
    from services.conversion_api import _upload_path, OUTPUT_ROOT
    assert _upload_path("job", "folder/å›¾çº¸.dwg") == OUTPUT_ROOT / "job/source/å›¾çº¸.dwg"
    assert _upload_path("job", "..\\diagram.dwg") == OUTPUT_ROOT / "job/source/diagram.dwg"

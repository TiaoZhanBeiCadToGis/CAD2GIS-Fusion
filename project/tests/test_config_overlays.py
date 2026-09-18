from __future__ import annotations

from pathlib import Path
import hashlib
import json

from cad2gis.config import AppConfig
from cad2gis.reviewed_profiles import resolve_config
from cad2gis.capability_model import CapabilityName
from profile_test_helpers import resolved_builtin_profile


def test_semantic_profile_deep_merges_without_replacing_global_config(tmp_path: Path) -> None:
    profile = tmp_path / "unseen_network.yaml"
    profile.write_text(
        """
telecom_delivery:
  building_label_boundary_tolerance: 0.75
  rooted_delivery:
    project_code: NET-ZONE-01
""".lstrip(),
        encoding="utf-8",
    )

    config = AppConfig().load().apply_semantic_profile(profile)
    assert config.get("telecom_delivery").get("rooted_delivery") is None
    source = tmp_path / "reviewed.dwg"
    source.write_bytes(b"reviewed source")
    (tmp_path / "reviewed_drawings.json").write_text(json.dumps({"drawings": [{
        "sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "profile": profile.name,
    }]}))
    config._config_dir = tmp_path
    config = resolve_config(config, source)
    delivery = config.get("telecom_delivery")
    assert delivery["building_label_boundary_tolerance"] == 0.75
    assert delivery["rooted_delivery"]["project_code"] == "NET-ZONE-01"
    assert "topology_snap_distance" in delivery
    assert config.get("semantic_profile_source") == str(profile.resolve())


def test_default_config_contains_no_project_specific_rooted_delivery() -> None:
    config = AppConfig().load()
    delivery = config.get("telecom_delivery")

    assert "rooted_delivery" not in delivery
    assert "root_site_promotion" not in delivery
    assert delivery["fdt_port_contact_tolerance"] == 0.75
    assert "building_human_verified_assignments" not in delivery
    assert delivery.get("region_code") in (None, "")
    assert "profile_region_codes" not in delivery
    assert delivery["service_resolution_strategy"] == "auto"
    assert delivery["homepass_allow_ordered_open_area_closure"] is False
    assert delivery["homepass_code_prefix"] == ""
    capabilities = config.get("capabilities")
    assert set(capabilities) == {item.value for item in CapabilityName}
    assert all(
        value["mode"] in {"auto", "disabled"}
        for value in capabilities.values()
    )
    assert not any(
        value.get("authorized", False)
        for value in capabilities.values()
    )


def test_gorontalo_profile_enables_validated_homepass_area_contract() -> None:
    config = resolved_builtin_profile("gorontalo_dmph.yaml")

    delivery = config.get("telecom_delivery")
    assert delivery["service_resolution_strategy"] == "homepass_fat_area"
    assert delivery["homepass_annotation_layers"] == ["Home Number"]
    assert delivery["homepass_area_layers"] == ["FAT AREA FDT 1"]
    assert delivery["homepass_service_boite_types"] == ["FAT"]
    assert delivery["homepass_area_boite_tolerance"] == 8.0
    assert delivery["homepass_allow_ordered_open_area_closure"] is True
    assert delivery["homepass_code_prefix"] == "IDN-GOR-BAT"

    class_override = delivery["class_overrides"]["SLING_WIRE"]
    assert class_override == {
        "from_layer": "CABLE",
        "target_layer": "INFRASTRUCTURE",
        "target_standard_code": "4204011",
        "target_type": "AERIEN",
        "topology_role": "PHYSICAL_SUPPORT",
    }

    cable_delivery = delivery["cable_delivery"]
    assert cable_delivery["strategy"] == "multi_root_downstream_code"
    assert cable_delivery["project_code"] == "IDN-GOR"
    assert cable_delivery["root_bindings"] == {
        "DMPH-1.010": "FDT-01",
        "DMPH-2.011": "FDT-02",
    }
    assert cable_delivery["role_prefixes"] == {
        "TRANSPORT": "CTR",
        "DISTRIBUTION": "CDI",
        "RACCORDEMENT": "CDR",
    }
    assert cable_delivery["fibre_module_size"] == 12
    assert cable_delivery["fibre_module_decision_source"] == "HUMAN_REVIEW_20260902"
    assert cable_delivery["reviewed_tube_conflicts"] == {
        "48": {
            "legend_cable_spec": "FIBER 48C/4T",
            "legend_tube_count": 4,
        },
    }
    capabilities = config.get("capabilities")
    assert capabilities["homepass_area_service"]["authorized"] is True
    assert capabilities["rooted_optical_network"]["authorized"] is True
    assert capabilities["carrier_network"]["authorized"] is True
    assert config.get("capability_planning") == {
        "execute_plan": True,
        "enforce_shadow_equivalence": True,
    }


def test_aga_profile_authorizes_building_and_schematic_capabilities() -> None:
    config = resolved_builtin_profile("aga_alb_tr2.yaml")

    capabilities = config.get("capabilities")
    assert capabilities["terminal_building_service"]["authorized"] is True
    assert capabilities["rooted_optical_network"]["authorized"] is True
    assert capabilities["schematic_fibre_allocation"]["authorized"] is True
    assert capabilities["multidimensional_classification"]["authorized"] is True
    assert capabilities["terminal_building_service"][
        "defer_relation_uniqueness_to_resolver"
    ] is True
    assert config.get("capability_planning") == {
        "execute_plan": True,
        "enforce_shadow_equivalence": True,
    }

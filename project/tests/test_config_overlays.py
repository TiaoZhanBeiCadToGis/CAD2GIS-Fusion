from __future__ import annotations

from pathlib import Path

from cad2gis.config import AppConfig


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


def test_gorontalo_profile_enables_validated_homepass_area_contract() -> None:
    root = Path(__file__).resolve().parents[1]

    config = AppConfig().load().apply_semantic_profile(
        root / "config" / "semantic_profiles" / "gorontalo_dmph.yaml"
    )

    delivery = config.get("telecom_delivery")
    assert delivery["service_resolution_strategy"] == "homepass_fat_area"
    assert delivery["homepass_annotation_layers"] == ["Home Number"]
    assert delivery["homepass_area_layers"] == ["FAT AREA FDT 1"]
    assert delivery["homepass_service_boite_types"] == ["FAT"]
    assert delivery["homepass_area_boite_tolerance"] == 8.0
    assert delivery["homepass_allow_ordered_open_area_closure"] is True
    assert delivery["homepass_code_prefix"] == "IDN-GOR-BAT"

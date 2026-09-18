"""Resolve built-in compositions through the production source/evidence gates."""
from pathlib import Path

from cad2gis.config import AppConfig
from cad2gis.profile_layers import resolve_parsed_config
from cad2gis.reviewed_profiles import resolve_config
from test_profile_layers import building_evidence, homepass_evidence


def resolved_builtin_profile(filename):
    root = Path(__file__).resolve().parents[1]
    if filename == "gorontalo_dmph.yaml":
        source = root / "data/cad_input/APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg"
        primitives, annotations = homepass_evidence()
        primitives[0].layer = "FAT AREA FDT 1"
    elif filename == "aga_alb_tr2.yaml":
        source = root / "data/cad_input/AGA-Al Baraka TR2-含坐标系.dwg"
        primitives, annotations = building_evidence()
    else:
        raise ValueError(f"Unknown built-in test composition: {filename}")
    config = AppConfig().load().apply_semantic_profile(root / "config/semantic_profiles" / filename)
    # Merely selecting a recipe must never load its project facts.
    assert not config.get("telecom_delivery").get("region_code")
    prepared = resolve_config(config, source)
    effective = resolve_parsed_config(prepared, source, primitives, annotations)
    assert effective.get("profile_resolution")["project_facts"]["status"] == "APPLIED"
    assert effective.get("profile_resolution")["merge_order"] == ["core", "family", "project_facts"]
    assert not config.get("telecom_delivery").get("region_code")
    return effective

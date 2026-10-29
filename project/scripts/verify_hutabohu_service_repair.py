"""Verify an actual worker delivery after legend/FAT applicability repair.

Run the worker first with run_corpus.py --ids ID-Hutabohu. This acceptance
check never substitutes fixture features for the delivered business objects.
"""
from pathlib import Path
import argparse
import hashlib
import json
import sys

import geopandas as gpd
import pandas as pd

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from cad2gis.delivery_fingerprint import STRICT_FIELDS, fingerprint_frame
from corpus_history import history_delivery


def verify(phase, baseline):
    root = PROJECT/"data/cad_input"
    current = root/"runs"/phase/"ID-Hutabohu"
    previous = history_delivery(root, baseline, "ID-Hutabohu")
    receipt = json.loads((current/"result.json").read_text(encoding="utf-8"))
    assert receipt["status"] == "COMPLETED", receipt.get("error")
    result = receipt["result"]
    stats = result["stats"]
    assert result["total_gis_features"] == 971
    capability = stats["capabilities"]["source"]["homepass_area_service"]
    assert capability["status"] == "AVAILABLE"
    devices = [ref for ref in capability["evidence_refs"] if ref.startswith("BOITE:")]
    assert len(devices) == 43 and "BOITE:35FB" not in devices
    service = stats["telecom_delivery"]["service_relationships"]
    assert service["selected"] == "homepass_fat_area"
    assert service["homepass"]["matched_homepasses"] == 682
    assert service["homepass"]["added"] == 682
    expected = dict(SITE=2, BOITE=43, PTECH=167, IMB=682, CABLE=43,
                    INFRASTRUCTURE=31, ZPM=2, ZNRO=1)
    allowed = {"SITE": {"35D6"}, "BOITE": {"35FB"}, "PTECH": {"6668"}}
    old_gpkg = next((previous/"gpkg").glob("*.gpkg"))
    new_gpkg = next((current/"delivery/gpkg").glob("*.gpkg"))
    golden_gpkg = next((PROJECT/"data/output/final/Indonesia/gpkg").glob("*.gpkg"))
    evidence_fields = ("SOURCE_FOOTPRINT_WKT", "SOURCE_PORT_COORDINATES",
        "SOURCE_ENDPOINT_IDENTITIES", "SOURCE_CABLE_HANDLES", "ORIGINAL_ROUTE_WKT",
        "SOURCE_WALK_VERTEX_INDICES", "SOURCE_WALK_VERTEX_START", "SOURCE_WALK_VERTEX_END",
        "SOURCE_WALK_DEVICE_HANDLES", "SOURCE_WALK_GEOMETRY_WKT", "ASSEMBLY_RULE_ID",
        "SITE_SOURCE_FOOTPRINT_WKT", "SITE_SOURCE_PORTS", "SITE_SOURCE_PORTS_WKT",
        "SITE_SOURCE_PORT_COUNT", "TOPOLOGY_PORTS_WKT", "TOPOLOGY_PORT_COUNT",
        "TOPOLOGY_PORT_SOURCE", "SOURCE_SITE_PORT", "SOURCE_SITE_PORT_END")
    layers = {}
    house_deltas, zone_deltas = [], []
    assignments = {row["source_handle"]: row for row in service["homepass"]["accepted_assignments"]}
    assert service["homepass"]["unique_area_boite_assignments"] == 43
    assert service["homepass"]["area_boite_matching_evidence"] == "UNIQUE_COMPLETE_AREA_BOITE_MATCHING"
    for layer, count in expected.items():
        old = gpd.read_file(old_gpkg, layer=layer)
        new = gpd.read_file(new_gpkg, layer=layer)
        golden = gpd.read_file(golden_gpkg, layer=layer)
        strict = [field for field in STRICT_FIELDS[layer] if field in golden.columns]
        golden_fp = fingerprint_frame(golden, key_fields=["HANDLE"], field_names=strict)
        current_fp = fingerprint_frame(new, key_fields=["HANDLE"], field_names=strict)
        assert golden_fp == current_fp, (layer, "original fixed golden strict fields or geometry changed")
        assert len(new) == count, (layer, len(new), count)
        removed = set(old.HANDLE)-set(new.HANDLE)
        assert removed == allowed.get(layer, set()), (layer, removed)
        assert not set(new.HANDLE)-set(old.HANDLE), (layer, "unexpected additions")
        old = old[~old.HANDLE.isin(removed)]
        # Removing a null-valued legend row changes nullable GPKG count
        # columns from float to integer. Compare their numerical evidence,
        # preserving every count rather than treating 1 and 1.0 as a delta.
        for field in ("SITE_SOURCE_PORT_COUNT", "TOPOLOGY_PORT_COUNT"):
            if field in old and field in new:
                old = old.copy()
                old[field] = pd.to_numeric(old[field]).astype(float)
                new[field] = pd.to_numeric(new[field]).astype(float)
        fields = list(dict.fromkeys(field for field in (*STRICT_FIELDS[layer], *evidence_fields)
                                    if field in old.columns))
        assert all(field in new.columns for field in fields), (layer, "missing strict/source field")
        before = fingerprint_frame(old, key_fields=["HANDLE"], field_names=fields)
        after = fingerprint_frame(new, key_fields=["HANDLE"], field_names=fields)
        restored = old.copy()
        new_by = new.set_index("HANDLE", drop=False)
        golden_by = golden.set_index("HANDLE", drop=False)
        if layer == "IMB":
            old_by = old.set_index("HANDLE", drop=False)
            changed = [handle for handle in old_by.index
                       if (old_by.loc[handle,"BPE_CODE"] or "") != (new_by.loc[handle,"BPE_CODE"] or "")]
            assert len(changed) == 64, ("unexpected restored house relation count", len(changed))
            for handle in changed:
                prior, row = old_by.loc[handle], new_by.loc[handle]
                assert pd.isna(prior.BPE_CODE) or not str(prior.BPE_CODE).strip(), handle
                assert row.BPE_CODE == golden_by.loc[handle,"BPE_CODE"], handle
                proof = assignments[row.SOURCE_HANDLE]
                assert proof["bpe_code"] == row.BPE_CODE
                assert proof["service_area_source_handle"] == row.SERVICE_AREA_SOURCE_HANDLE
                assert proof["service_boite_source_handle"] == row.SERVICE_BOITE_SOURCE_HANDLE
                house_deltas.append(dict(handle=handle, before_bpe_code=None, after_bpe_code=row.BPE_CODE,
                    matching_evidence=row.AREA_BOITE_MATCHING_EVIDENCE, resolver_source_evidence=proof))
                restored.loc[restored.HANDLE.eq(handle),"BPE_CODE"] = row.BPE_CODE
        elif layer == "ZPM":
            changed = [handle for handle, geometry in zip(old.HANDLE,old.geometry)
                       if not geometry.equals_exact(new_by.loc[handle].geometry,0)]
            assert changed == ["ZPM-10F07::SERVICE_ROOT::FDT-01"], ("unexpected restored zone geometries", changed)
            for handle in changed:
                before_row = old[old.HANDLE.eq(handle)]
                after_row = new[new.HANDLE.eq(handle)]
                zone_deltas.append(dict(handle=handle,
                    before=fingerprint_frame(before_row,key_fields=["HANDLE"],field_names=[]),
                    after=fingerprint_frame(after_row,key_fields=["HANDLE"],field_names=[]),
                    symmetric_difference_area_native_crs=float(before_row.geometry.iloc[0].symmetric_difference(after_row.geometry.iloc[0]).area),
                    reason="Restored complete source service-tree relations; exact original golden geometry"))
                restored.loc[restored.HANDLE.eq(handle),"geometry"] = new_by.loc[handle].geometry
        comparison = fingerprint_frame(restored, key_fields=["HANDLE"], field_names=fields)
        assert comparison == after, (layer, "unexpected strict/source/geometry delta beyond explicit golden restorations", before, after)
        layers[layer] = dict(count=count, removed_source_legend_samples=sorted(removed),
                             fields=fields, source_v3_before=before, after=after,
                             equal_without_restoration=before==after, equal_after_explicit_restoration=True,
                             original_fixed_golden=golden_fp, golden_equal=True)
    qgis = json.loads((current/"delivery/qgis-validation.json").read_text(encoding="utf-8"))
    assert qgis["passed"] is True
    frozen_files = ("config/profile_families/homepass_fat.yaml", "cad2gis/profile_schema.py",
                    "cad2gis/capability_detection.py",
                    "tests/test_legend_grid_partition.py")
    report = dict(phase=phase, baseline=baseline,
                  baseline_geopackage_sha256=hashlib.sha256(old_gpkg.read_bytes()).hexdigest(),
                  original_fixed_golden_geopackage_sha256=hashlib.sha256(golden_gpkg.read_bytes()).hexdigest(),
                  passed=True, total_business_features=971,
                  physical_house_count=682, physical_fat_capability_witnesses=devices,
                  source_v3_restored_house_relations=house_deltas, source_v3_restored_zones=zone_deltas,
                  qgis_passed=True, layers=layers, engineering_approval=False,
                  file_hashes={name: hashlib.sha256((PROJECT/name).read_bytes()).hexdigest()
                               for name in frozen_files})
    target = root/"inspection"/(phase+"-validation.json")
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(dict(passed=True, phase=phase, counts=expected,
                          total=971, report=str(target)), ensure_ascii=False))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", default="hutabohu-service-repair-20261027")
    parser.add_argument("--baseline", default="source-completeness-20261027-v3")
    arguments = parser.parse_args()
    verify(arguments.phase, arguments.baseline)

from __future__ import annotations

import hashlib
from pathlib import Path

from cad2gis.survey_scenarios import FactStatus
from cad2gis.survey_scenarios.sources import load_source_pair
from scripts.freeze_design_input import BUSINESS_LAYERS


def _hash_sidecars(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_projection_keeps_survey_facts_and_masks_bpe_code(source_pair, policy) -> None:
    from cad2gis.survey_scenarios import project_source_pair

    pair = load_source_pair(source_pair.survey, source_pair.full, policy)
    scenario = project_source_pair(pair, policy)

    assert len(scenario.public_layers["SITE"]) == 1
    assert len(scenario.public_layers["IMB"]) == 2
    assert all(
        scenario.public_layers[name].empty
        for name in BUSINESS_LAYERS
        if name not in {"SITE", "IMB"}
    )
    assert scenario.public_layers["IMB"]["BPE_CODE"].isna().all()
    assert scenario.masked_fields == ("IMB.BPE_CODE",)
    assert scenario.hidden_layers["IMB"]["BPE_CODE"].notna().all()
    assert scenario.public_layers["IMB"].crs == pair.survey_layers["IMB"].crs
    assert tuple(scenario.public_layers["BOITE"].columns) == tuple(pair.survey_layers["BOITE"].columns)


def test_projection_records_public_provenance_hidden_mask_and_correspondence(source_pair, policy) -> None:
    from cad2gis.survey_scenarios import project_source_pair

    scenario = project_source_pair(load_source_pair(source_pair.survey, source_pair.full, policy), policy)
    evidence_keys = {
        (item.layer, item.object_code, item.field)
        for item in scenario.evidence
        if item.visibility == "PUBLIC"
    }
    for layer in ("SITE", "IMB"):
        for _, row in scenario.public_layers[layer].iterrows():
            for field, value in row.items():
                if field != "BPE_CODE" and value is not None and not getattr(value, "is_empty", False):
                    assert (layer, row["CODE"], field) in evidence_keys

    public_evidence = [item for item in scenario.evidence if item.visibility == "PUBLIC"]
    assert all(item.status is FactStatus.SOURCE for item in public_evidence)
    assert all(item.source_ref.startswith("survey/") for item in public_evidence)
    masked = [item for item in scenario.evidence if item.layer == "IMB" and item.field == "BPE_CODE"]
    assert masked
    assert {item.visibility for item in masked} == {"HIDDEN"}
    assert {item.rule_id for item in masked} == {"MASK_NULL"}
    assert all(item.status is not FactStatus.SYNTHETIC for item in scenario.evidence)

    correspondences = {(item.layer, item.public_code, item.truth_code) for item in scenario.correspondences}
    assert ("IMB", "IMB-1", "IMB-1") in correspondences
    assert ("IMB", "IMB-2", "IMB-2") in correspondences
    assert ("SITE", "NRO-1", "NRO-1") in correspondences


def test_projection_is_source_immutable_and_deterministic(source_pair, policy) -> None:
    from cad2gis.survey_scenarios import project_source_pair

    before = _hash_sidecars(source_pair.survey.parent)
    pair = load_source_pair(source_pair.survey, source_pair.full, policy)
    first = project_source_pair(pair, policy)
    second = project_source_pair(pair, policy)
    after = _hash_sidecars(source_pair.survey.parent)

    assert before == after
    assert first.semantic_digest == second.semantic_digest
    assert first.source_fingerprints == second.source_fingerprints

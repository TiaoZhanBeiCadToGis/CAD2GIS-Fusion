from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest
import yaml
from cad2gis.design.evidence_corpus import (
    EvidenceCorpusError,
    EvidenceDecisionStatus,
    EvidenceSourceRole,
    load_engineering_evidence_corpus,
)


def _valid_payload():
    return {
        "schema_version": "1.0",
        "corpus_id": "TEST-CORPUS",
        "corpus_version": "1.0.0",
        "sources": [
            {
                "source_id": "SURVEY-1",
                "source_kind": "GPKG",
                "logical_reference": "DATA_ROOT:survey/input.gpkg",
                "sha256": None,
                "size_bytes": None,
                "scope_type": "PROJECT",
                "scope_ref": "HCA02",
                "authority": "PROJECT_SOURCE",
                "license_or_confidentiality": "INTERNAL",
                "content_roles": ["SURVEY_INPUT"],
                "locator_scheme": "layer/feature",
            }
        ],
        "observations": [
            {
                "observation_id": "OBS-2",
                "source_id": "SURVEY-1",
                "locator": "IMB/count",
                "subject_type": "LAYER",
                "subject_ref": "IMB",
                "predicate": "AGGREGATE_COUNT",
                "value": 100,
                "unit": "FEATURES",
                "evidence_class": "SOURCE_FACT",
                "confidence": 1.0,
                "scope_type": "PROJECT",
                "scope_ref": "HCA02",
                "decision_status": "ACCEPTED",
                "notes": None,
            },
            {
                "observation_id": "OBS-1",
                "source_id": "SURVEY-1",
                "locator": "IMB/fields",
                "subject_type": "FIELD",
                "subject_ref": "IMB.NB_LOC_TOT",
                "predicate": "FIELD_PRESENCE",
                "value": True,
                "unit": None,
                "evidence_class": "SOURCE_FACT",
                "confidence": 1.0,
                "scope_type": "PROJECT",
                "scope_ref": "HCA02",
                "decision_status": "ACCEPTED",
                "notes": None,
            },
        ],
        "conflicts": [
            {
                "conflict_id": "CONFLICT-1",
                "observation_refs": ["OBS-1", "OBS-2"],
                "decision_status": "UNRESOLVED",
                "selected_observation_id": None,
                "notes": "Synthetic shape fixture.",
            }
        ],
    }


def _write(tmp_path: Path, payload: dict, name: str = "corpus.yaml") -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return path


def test_valid_corpus_is_immutable_and_deterministic(tmp_path):
    corpus = load_engineering_evidence_corpus(_write(tmp_path, _valid_payload()))

    assert [item.observation_id for item in corpus.observations] == ["OBS-1", "OBS-2"]
    assert corpus.source("SURVEY-1").content_roles == (EvidenceSourceRole.SURVEY_INPUT,)
    assert corpus.observation("OBS-1").decision_status is EvidenceDecisionStatus.ACCEPTED
    assert len(corpus.digest) == 64 and corpus.digest == corpus.digest.upper()
    with pytest.raises(TypeError):
        corpus.observation("OBS-1").value["changed"] = True


def test_corpus_digest_is_order_independent_but_semantic_changes_are_not(tmp_path):
    first_payload = _valid_payload()
    reordered = deepcopy(first_payload)
    reordered["observations"].reverse()
    reordered["sources"][0]["content_roles"] = list(
        reversed(reordered["sources"][0]["content_roles"])
    )
    changed = deepcopy(first_payload)
    changed["observations"][0]["value"] = 101

    first = load_engineering_evidence_corpus(_write(tmp_path, first_payload, "a.yaml"))
    second = load_engineering_evidence_corpus(_write(tmp_path, reordered, "b.yaml"))
    third = load_engineering_evidence_corpus(_write(tmp_path, changed, "c.yaml"))

    assert first.digest == second.digest
    assert first.digest != third.digest


def test_runtime_source_roots_do_not_change_logical_corpus_digest(tmp_path):
    path = _write(tmp_path, _valid_payload())

    left = load_engineering_evidence_corpus(path, source_roots={"DATA_ROOT": "D:/one"})
    right = load_engineering_evidence_corpus(path, source_roots={"DATA_ROOT": "E:/two"})

    assert left.digest == right.digest
    assert left.resolved_sources["SURVEY-1"] != right.resolved_sources["SURVEY-1"]


def test_corpus_rejects_absolute_logical_reference(tmp_path):
    payload = _valid_payload()
    payload["sources"][0]["logical_reference"] = "C:/developer/private/input.gpkg"

    with pytest.raises(EvidenceCorpusError) as caught:
        load_engineering_evidence_corpus(_write(tmp_path, payload))

    assert caught.value.code == "ABSOLUTE_LOGICAL_REFERENCE"


@pytest.mark.parametrize(
    ("predicate", "value"),
    [
        ("OBJECT_BOX_ASSIGNMENT", "BPE-17"),
        ("CABLE_ENDPOINT", "PTECH-9"),
        ("SERVICE_PATH", ["PM-1", "BPE-17", "IMB-8"]),
        ("ZONE_MEMBERSHIP", "ZPM-2"),
        ("CONTENT_ROLE", "SURVEY_INPUT"),
        ("CONTENT_ROLE", "EXISTING_RESOURCE"),
    ],
)
def test_hidden_truth_cannot_be_accepted_as_object_assignment_or_runtime_input(
    tmp_path,
    predicate,
    value,
):
    payload = _valid_payload()
    payload["sources"][0]["content_roles"] = ["HIDDEN_TRUTH"]
    payload["observations"] = [
        {
            **payload["observations"][0],
            "observation_id": "HIDDEN-OBS",
            "predicate": predicate,
            "value": value,
            "decision_status": "ACCEPTED",
        }
    ]
    payload["conflicts"] = []

    with pytest.raises(EvidenceCorpusError) as caught:
        load_engineering_evidence_corpus(_write(tmp_path, payload))

    assert caught.value.code == "HIDDEN_TRUTH_LEAKAGE"


def test_hidden_truth_allows_explicit_non_assigning_aggregate_observation(tmp_path):
    payload = _valid_payload()
    payload["sources"][0]["content_roles"] = ["HIDDEN_TRUTH"]
    payload["observations"] = [payload["observations"][0]]
    payload["conflicts"] = []

    corpus = load_engineering_evidence_corpus(_write(tmp_path, payload))

    assert corpus.observations[0].predicate == "AGGREGATE_COUNT"


def test_evidence_corpus_contracts_are_exported_from_design_package():
    from cad2gis.design import (
        EngineeringEvidenceCorpus,
        EvidenceCorpusError,
        load_engineering_evidence_corpus,
    )

    assert EngineeringEvidenceCorpus.__name__ == "EngineeringEvidenceCorpus"
    assert EvidenceCorpusError.__name__ == "EvidenceCorpusError"
    assert callable(load_engineering_evidence_corpus)

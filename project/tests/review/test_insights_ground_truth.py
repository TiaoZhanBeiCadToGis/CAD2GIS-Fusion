from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from cad2gis.knowledge.models import StandardChunk, StandardDocument
from cad2gis.review.ground_truth import GroundTruthError, evaluate_ground_truth
from cad2gis.review.insights import SoftInsightError, generate_soft_insights
from cad2gis.review.models import ReviewFinding, ReviewRun
from cad2gis.review.workspace import ReviewWorkspace


@pytest.fixture
def review_run() -> ReviewRun:
    finding = ReviewFinding.create(
        input_version="INPUT-1",
        rule_version="REVIEW-MVP-1.0.0",
        rule_id="TOP-001",
        status="FAIL",
        severity="ERROR",
        category="TOPOLOGY",
        summary="Fixture cable endpoint needs review.",
        layer="CABLE",
        feature_refs=("CABLE:C-1", "BOITE:B-1"),
        discriminator="fixture",
        expected={"connected": True},
        actual={"connected": False},
        evidence=({"source": "fixture geometry"},),
        source_references=("internal:TOP-001",),
        remediation="Review the source endpoint evidence.",
    )
    dataset = SimpleNamespace(
        input_version="INPUT-1",
        input_sha256="A" * 64,
        target_type="CONVERSION",
    )
    return ReviewRun.create(
        dataset=dataset,
        rule_version="REVIEW-MVP-1.0.0",
        profile="eight_layer",
        evaluations=(),
        findings=(finding,),
    )


@pytest.fixture
def insight_chunk() -> StandardChunk:
    document = StandardDocument(
        document_id="fixture-standard",
        title="Fixture standard",
        version="v1",
        source_path=Path("fixture.pdf"),
        sha256="B" * 64,
        profiles=("*",),
        review_status="REVIEWED_REFERENCE",
        object_types=("CABLE",),
        rule_ids=("TOP-001",),
    )
    return StandardChunk.create(
        chunk_id="KCH-INSIGHT-1",
        document=document,
        section="Topology",
        page_start=12,
        page_end=12,
        text="Synthetic reference text without a real threshold.",
        extraction_status="EXTRACTED",
    )


class _Retriever:
    def __init__(self, chunk) -> None:
        self.chunk = chunk

    def retrieve_for_finding(self, finding, profile):
        return (self.chunk,)


class _Model:
    model = "qwen3:4b"
    model_digest = "fixture-model-digest"

    def __init__(self, record=None) -> None:
        self.record = record

    def chat_json(self, model, system, prompt, *, schema, options, telemetry, timeout):
        request = json.loads(prompt)
        finding = request["findings"][0]
        chunk = request["standard_chunks"][0]
        record = self.record or {
            "status": "NEEDS_REVIEW",
            "summary": "Compare the endpoint annotation with the cited reference.",
            "finding_refs": [finding["finding_id"]],
            "rule_refs": [finding["rule_id"]],
            "object_refs": finding["feature_refs"],
            "standard_refs": [chunk["chunk_id"]],
            "rationale": "The hard finding and standard excerpt are both available.",
            "needs_human_review": True,
        }
        telemetry.append({"done_reason": "stop"})
        return json.dumps({"insights": [record]})


def test_soft_insight_cannot_change_hard_rule_status(review_run, insight_chunk) -> None:
    before = review_run.to_record()
    insights = generate_soft_insights(
        review_run, _Retriever(insight_chunk), _Model()
    )

    assert insights.items[0].decision_authority == "LOCAL_LLM"
    assert insights.items[0].status in {
        "INFO", "WARNING", "SUGGESTION", "NEEDS_REVIEW"
    }
    assert review_run.to_record() == before


def test_insight_reuses_exact_inference_cache_and_reports_requests(review_run, insight_chunk, tmp_path):
    model = _Model()
    model.cache_path = str(tmp_path / 'insights.sqlite3')
    first = generate_soft_insights(review_run, _Retriever(insight_chunk), model)
    assert first.telemetry['api_requests'] == 1
    def unexpected(*args, **kwargs):
        pytest.fail('Warm cache must avoid another model request')
    model.chat_json = unexpected
    second = generate_soft_insights(review_run, _Retriever(insight_chunk), model)
    assert second.items == first.items
    assert second.telemetry['cache_hit'] and second.telemetry['api_requests'] == 0


def test_soft_insight_rejects_fabricated_finding_ref(review_run, insight_chunk) -> None:
    record = {
        "status": "WARNING",
        "summary": "Fixture",
        "finding_refs": ["RF-MADE-UP"],
        "rule_refs": ["TOP-001"],
        "object_refs": ["CABLE:C-1"],
        "standard_refs": [insight_chunk.chunk_id],
        "rationale": "Fixture rationale.",
        "needs_human_review": True,
    }
    with pytest.raises(SoftInsightError, match="INSIGHT_REFERENCE_INVALID"):
        generate_soft_insights(review_run, _Retriever(insight_chunk), _Model(record))


def test_accuracy_is_null_without_frozen_ground_truth(review_run) -> None:
    metrics = evaluate_ground_truth(review_run, None)

    assert metrics["accuracy"] is None
    assert metrics["null_reason"] == "FROZEN_GROUND_TRUTH_REQUIRED"


def test_frozen_ground_truth_metrics_use_only_declared_denominator(
    tmp_path, review_run
) -> None:
    finding_id = review_run.findings[0].finding_id
    payload = {
        "schema_version": "1.0",
        "review_run_id": review_run.review_run_id,
        "dataset_sha256": review_run.input_sha256,
        "rule_version": review_run.rule_version,
        "reviewers": ["TL", "GIS-A"],
        "labels": [
            {"item_id": "positive-hit", "finding_id": finding_id, "ground_truth_positive": True},
            {"item_id": "negative-clear", "finding_id": None, "ground_truth_positive": False},
        ],
    }
    payload["manifest_sha256"] = sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest().upper()
    path = tmp_path / "ground-truth.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    metrics = evaluate_ground_truth(review_run, path)

    assert metrics["denominator"] == 2
    assert metrics["accuracy"] == 1.0
    assert metrics["precision"] == 1.0
    assert metrics["recall"] == 1.0
    assert metrics["false_positive_rate"] == 0.0

    payload["dataset_sha256"] = "C" * 64
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(GroundTruthError):
        evaluate_ground_truth(review_run, path)


def test_workspace_keeps_insight_decisions_in_a_separate_journal(
    review_job, insight_chunk
) -> None:
    workspace = ReviewWorkspace.open(review_job)
    hard_run = workspace.analyze("CONVERSION")
    assert hard_run.findings
    before = hard_run.to_record()

    insight_run = workspace.generate_insights(
        _Retriever(insight_chunk), _Model(), hard_run.review_run_id
    )
    repeated = workspace.generate_insights(_Retriever(insight_chunk), _Model(), hard_run.review_run_id)
    assert repeated.run_id == insight_run.run_id
    decision = workspace.record_insight_decision(
        hard_run.review_run_id,
        insight_run.items[0].insight_id,
        "CONFIRMED",
        "TL",
        "Fixture insight checked against source evidence.",
        expected_revision=0,
    )

    assert decision["revision"] == 1
    assert hard_run.to_record() == before
    summary = workspace.summary(hard_run.review_run_id)
    assert summary["soft_insights"]["decision_authority"] == "LOCAL_LLM"
    assert summary["metrics"]["accuracy"] is None

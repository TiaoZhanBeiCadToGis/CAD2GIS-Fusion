"""Metrics computed only from a hash-frozen, human-labelled denominator."""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from typing import Any

from .models import ReviewRun


class GroundTruthError(ValueError):
    pass


def _null_metrics() -> dict[str, object]:
    return {
        "ground_truth_available": False,
        "denominator": 0,
        "accuracy": None,
        "precision": None,
        "recall": None,
        "false_positive_rate": None,
        "null_reason": "FROZEN_GROUND_TRUTH_REQUIRED",
    }


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def evaluate_ground_truth(
    review_run: ReviewRun, frozen_manifest: str | Path | None
) -> dict[str, object]:
    if frozen_manifest is None:
        return _null_metrics()
    path = Path(frozen_manifest)
    if path.is_symlink() or not path.is_file():
        raise GroundTruthError("GROUND_TRUTH_FILE_INVALID")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise GroundTruthError("GROUND_TRUTH_JSON_INVALID") from exc
    required = {
        "schema_version", "review_run_id", "dataset_sha256", "rule_version",
        "reviewers", "labels", "manifest_sha256",
    }
    if not isinstance(payload, dict) or set(payload) != required:
        raise GroundTruthError("GROUND_TRUTH_SCHEMA_INVALID")
    claimed = str(payload.pop("manifest_sha256")).upper()
    actual = sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")).hexdigest().upper()
    if claimed != actual:
        raise GroundTruthError("GROUND_TRUTH_HASH_MISMATCH")
    if (
        payload["schema_version"] != "1.0"
        or payload["review_run_id"] != review_run.review_run_id
        or str(payload["dataset_sha256"]).upper() != review_run.input_sha256.upper()
        or payload["rule_version"] != review_run.rule_version
    ):
        raise GroundTruthError("GROUND_TRUTH_BINDING_MISMATCH")
    reviewers = payload["reviewers"]
    labels = payload["labels"]
    if (
        not isinstance(reviewers, list)
        or not reviewers
        or not all(isinstance(item, str) and item.strip() for item in reviewers)
        or len(set(reviewers)) != len(reviewers)
        or not isinstance(labels, list)
        or not labels
    ):
        raise GroundTruthError("GROUND_TRUTH_SCHEMA_INVALID")
    finding_ids = {item.finding_id for item in review_run.findings}
    seen: set[str] = set()
    tp = tn = fp = fn = 0
    for label in labels:
        if not isinstance(label, dict) or set(label) != {
            "item_id", "finding_id", "ground_truth_positive"
        }:
            raise GroundTruthError("GROUND_TRUTH_LABEL_INVALID")
        item_id = label["item_id"]
        finding_id = label["finding_id"]
        truth = label["ground_truth_positive"]
        if (
            not isinstance(item_id, str) or not item_id.strip() or item_id in seen
            or (finding_id is not None and (not isinstance(finding_id, str) or not finding_id.strip()))
            or not isinstance(truth, bool)
        ):
            raise GroundTruthError("GROUND_TRUTH_LABEL_INVALID")
        seen.add(item_id)
        predicted = finding_id in finding_ids if finding_id is not None else False
        if truth and predicted:
            tp += 1
        elif truth:
            fn += 1
        elif predicted:
            fp += 1
        else:
            tn += 1
    denominator = len(labels)
    return {
        "ground_truth_available": True,
        "ground_truth_sha256": claimed,
        "reviewer_count": len(reviewers),
        "denominator": denominator,
        "true_positive": tp,
        "true_negative": tn,
        "false_positive": fp,
        "false_negative": fn,
        "accuracy": (tp + tn) / denominator,
        "precision": _ratio(tp, tp + fp),
        "recall": _ratio(tp, tp + fn),
        "false_positive_rate": _ratio(fp, fp + tn),
        "null_reason": None,
    }


__all__ = ["GroundTruthError", "evaluate_ground_truth"]

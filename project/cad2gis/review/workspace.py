"""Safe task-local orchestration for deterministic review runs."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
from typing import Any

from .adapter import load_conversion_dataset, load_design_version_dataset
from .catalog import load_rule_catalog
from .decisions import ALLOWED_DECISIONS, ReviewDecision
from .engine import ReviewEngine
from .metrics import calculate_review_metrics
from .models import ReviewRun
from .writers import verify_and_load_review, write_review_artifacts


_RUN_ID = re.compile(r"^RR-[A-F0-9]{20}$")


class ReviewWorkspaceError(RuntimeError):
    pass


class ReviewWorkspace:
    def __init__(self, root: Path, profile_name: str) -> None:
        self.root = root
        self.profile_name = profile_name
        self.catalog = load_rule_catalog(profile_name)

    @classmethod
    def open(
        cls, job_dir: str | Path, *, profile_name: str | None = None
    ) -> "ReviewWorkspace":
        root = Path(os.path.abspath(os.fspath(job_dir))).resolve(strict=True)
        if not (root / "conversion_manifest.json").is_file():
            raise ReviewWorkspaceError("REVIEW_JOB_INVALID: conversion manifest missing")
        profile = profile_name or cls._infer_profile(root)
        return cls(root, profile)

    @staticmethod
    def _infer_profile(root: Path) -> str:
        try:
            manifest = json.loads(
                (root / "conversion_manifest.json").read_text(encoding="utf-8")
            )
        except (OSError, json.JSONDecodeError):
            return "eight_layer"
        text = json.dumps(manifest.get("converter", {}), ensure_ascii=False).lower()
        for profile in ("morocco", "indonesia"):
            if profile in text:
                return profile
        return "eight_layer"

    def _run_directory(self, run_id: str) -> Path:
        if not _RUN_ID.fullmatch(str(run_id)):
            raise ReviewWorkspaceError("REVIEW_RUN_ID_INVALID")
        root = self.root / "review" / "runs"
        path = root / run_id
        if path.parent != root:
            raise ReviewWorkspaceError("REVIEW_RUN_ID_INVALID")
        return path

    def _write_current(self, run: ReviewRun) -> None:
        review_root = self.root / "review"
        review_root.mkdir(parents=True, exist_ok=True)
        temporary = review_root / ".current.json.tmp"
        temporary.write_text(json.dumps({
            "schema_version": "1.0", "review_run_id": run.review_run_id,
        }, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
        os.replace(temporary, review_root / "current.json")

    def analyze(
        self, target_type: str, *, version_id: str | None = None
    ) -> ReviewRun:
        target = str(target_type).strip().upper()
        if target == "CONVERSION":
            if version_id is not None:
                raise ReviewWorkspaceError("REVIEW_TARGET_INVALID: conversion has no version_id")
            dataset = load_conversion_dataset(self.root, self.catalog)
        elif target == "DESIGN_VERSION":
            if not version_id:
                raise ReviewWorkspaceError("REVIEW_VERSION_REQUIRED")
            dataset = load_design_version_dataset(self.root, version_id, self.catalog)
        else:
            raise ReviewWorkspaceError("REVIEW_TARGET_INVALID")
        run = ReviewEngine().run(dataset, self.catalog)
        destination = self._run_directory(run.review_run_id)
        if destination.exists():
            existing = verify_and_load_review(destination)
            if existing != run:
                raise ReviewWorkspaceError("REVIEW_RUN_COLLISION")
            self._write_current(existing)
            return existing
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(f"{destination.name}.tmp")
        if temporary.exists():
            raise ReviewWorkspaceError(
                f"REVIEW_TEMP_EXISTS: inspect and remove {temporary.name}"
            )
        write_review_artifacts(temporary, run, dataset)
        verify_and_load_review(temporary, expected_run_id=run.review_run_id)
        temporary.rename(destination)
        self._write_current(run)
        return run

    def _current_run_id(self) -> str:
        try:
            current = json.loads(
                (self.root / "review" / "current.json").read_text(encoding="utf-8")
            )
            return str(current["review_run_id"])
        except (OSError, KeyError, json.JSONDecodeError, TypeError) as exc:
            raise ReviewWorkspaceError("REVIEW_NOT_ANALYZED") from exc

    def _journal(self, run_id: str) -> tuple[dict[str, Any], Path]:
        path = self._run_directory(run_id) / "decisions.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ReviewWorkspaceError("REVIEW_JOURNAL_INVALID") from exc
        if payload.get("review_run_id") != run_id or not isinstance(payload.get("entries"), list):
            raise ReviewWorkspaceError("REVIEW_JOURNAL_INVALID")
        return payload, path

    def _insight_directory(self, run_id: str) -> Path:
        if not _RUN_ID.fullmatch(str(run_id)):
            raise ReviewWorkspaceError("REVIEW_RUN_ID_INVALID")
        return self.root / "review" / "insights" / run_id

    def generate_insights(self, retriever, model_client, review_run_id: str | None = None):
        """Generate a separate, non-authoritative local-model insight bundle."""

        from .insights import generate_soft_insights

        run_id = review_run_id or self._current_run_id()
        try:
            run = verify_and_load_review(self._run_directory(run_id))
            insight_run = generate_soft_insights(run, retriever, model_client)
        except (OSError, TypeError, ValueError) as exc:
            raise ReviewWorkspaceError(f"INSIGHT_GENERATION_FAILED: {exc}") from exc
        destination = self._insight_directory(run_id)
        if destination.exists():
            existing = json.loads((destination / "insights.json").read_text(encoding="utf-8"))
            # Cache transport telemetry is not part of the immutable insight or its decisions.
            comparable = lambda record: {k: v for k, v in record.items() if k != "telemetry"}
            if comparable(existing) != comparable(insight_run.to_record()):
                raise ReviewWorkspaceError("INSIGHT_RUN_CONFLICT")
            return insight_run
        temporary = destination.with_name(f"{destination.name}.tmp")
        if temporary.exists():
            raise ReviewWorkspaceError("INSIGHT_STAGING_EXISTS")
        temporary.mkdir(parents=True)
        (temporary / "insights.json").write_text(
            json.dumps(insight_run.to_record(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        (temporary / "decisions.json").write_text(
            json.dumps({
                "schema_version": "1.0", "review_run_id": run_id,
                "insight_run_id": insight_run.run_id, "revision": 0, "entries": [],
            }, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary.rename(destination)
        return insight_run

    def record_insight_decision(
        self,
        review_run_id: str,
        insight_id: str,
        decision: str,
        actor: str,
        reason: str,
        *,
        expected_revision: int,
    ) -> dict[str, Any]:
        allowed = {"CONFIRMED", "MODIFIED", "REJECTED", "NEEDS_INFORMATION"}
        value = str(decision).strip().upper()
        if value not in allowed:
            raise ReviewWorkspaceError("INSIGHT_DECISION_INVALID")
        directory = self._insight_directory(review_run_id)
        try:
            insight_run = json.loads((directory / "insights.json").read_text(encoding="utf-8"))
            path = directory / "decisions.json"
            journal = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ReviewWorkspaceError("INSIGHT_RUN_INVALID") from exc
        known = {item.get("insight_id") for item in insight_run.get("items", [])}
        if insight_id not in known or journal.get("revision") != expected_revision:
            raise ReviewWorkspaceError("INSIGHT_DECISION_REVISION_OR_ID_INVALID")
        if not all(isinstance(item, str) and item.strip() for item in (actor, reason)):
            raise ReviewWorkspaceError("INSIGHT_DECISION_INVALID")
        entry = {
            "revision": expected_revision + 1,
            "insight_id": insight_id,
            "decision": value,
            "actor": actor.strip(),
            "reason": reason.strip(),
        }
        journal["revision"] = entry["revision"]
        journal["entries"].append(entry)
        temporary = path.with_name(".decisions.json.tmp")
        temporary.write_text(
            json.dumps(journal, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, path)
        return entry

    def record_decision(
        self,
        review_run_id: str,
        finding_id: str,
        decision: str,
        actor: str,
        reason: str,
        *,
        expected_revision: int,
    ) -> ReviewDecision:
        value = str(decision).strip().upper()
        if value not in ALLOWED_DECISIONS:
            raise ReviewWorkspaceError("REVIEW_DECISION_INVALID")
        directory = self._run_directory(review_run_id)
        try:
            run = verify_and_load_review(directory)
        except (OSError, ValueError) as exc:
            raise ReviewWorkspaceError("REVIEW_RUN_INVALID") from exc
        if finding_id not in {item.finding_id for item in run.findings}:
            raise ReviewWorkspaceError("REVIEW_FINDING_NOT_FOUND")
        journal, path = self._journal(review_run_id)
        revision = int(journal.get("revision", -1))
        if revision != expected_revision:
            raise ReviewWorkspaceError(
                f"REVIEW_REVISION_CONFLICT: expected {expected_revision}, current {revision}"
            )
        try:
            entry = ReviewDecision.create(
                revision=revision + 1,
                review_run_id=review_run_id,
                finding_id=finding_id,
                decision=value,
                actor=actor,
                reason=reason,
            )
        except ValueError as exc:
            raise ReviewWorkspaceError(f"REVIEW_DECISION_INVALID: {exc}") from exc
        updated = {
            "schema_version": "1.0",
            "review_run_id": review_run_id,
            "revision": entry.revision,
            "entries": [*journal["entries"], entry.to_record()],
        }
        temporary = path.with_name(".decisions.json.tmp")
        temporary.write_text(
            json.dumps(updated, ensure_ascii=False, sort_keys=True, indent=2),
            encoding="utf-8",
        )
        os.replace(temporary, path)
        return entry

    def summary(self, review_run_id: str | None = None) -> dict[str, Any]:
        run_id = review_run_id or self._current_run_id()
        directory = self._run_directory(run_id)
        try:
            run = ReviewRun.from_record(json.loads(
                (directory / "review.json").read_text(encoding="utf-8")
            ))
        except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
            raise ReviewWorkspaceError("REVIEW_RUN_INVALID") from exc
        journal, _ = self._journal(run_id)
        decisions = tuple(ReviewDecision.from_record(item) for item in journal["entries"])
        latest: dict[str, dict[str, Any]] = {}
        for item in decisions:
            latest[item.finding_id] = item.to_record()
        relative = Path("review") / "runs" / run_id
        from .ground_truth import evaluate_ground_truth

        ground_truth_path = self.root / "review" / "ground_truth" / f"{run_id}.json"
        ground_truth = evaluate_ground_truth(
            run, ground_truth_path if ground_truth_path.is_file() else None
        )
        insight_summary = None
        insight_decisions = None
        insight_directory = self._insight_directory(run_id)
        if insight_directory.is_dir():
            try:
                insight_summary = json.loads(
                    (insight_directory / "insights.json").read_text(encoding="utf-8")
                )
                insight_decisions = json.loads(
                    (insight_directory / "decisions.json").read_text(encoding="utf-8")
                )
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                raise ReviewWorkspaceError("INSIGHT_RUN_INVALID") from exc
            if (
                insight_decisions.get("review_run_id") != run_id
                or not isinstance(insight_decisions.get("revision"), int)
                or not isinstance(insight_decisions.get("entries"), list)
            ):
                raise ReviewWorkspaceError("INSIGHT_RUN_INVALID")
        return {
            **run.to_record(),
            "metrics": calculate_review_metrics(run, decisions, ground_truth),
            "decision_revision": int(journal["revision"]),
            "latest_decisions": latest,
            "soft_insights": insight_summary,
            "soft_insight_decision_revision": (
                None if insight_decisions is None else insight_decisions["revision"]
            ),
            "soft_insight_decisions": (
                [] if insight_decisions is None else insight_decisions["entries"]
            ),
            "artifacts": {
                "json": (relative / "review.json").as_posix(),
                "geopackage": (relative / "review.gpkg").as_posix(),
                "html": (relative / "review.html").as_posix(),
                "metrics": (relative / "review_metrics.json").as_posix(),
                "manifest": (relative / "run_manifest.json").as_posix(),
                **({} if insight_summary is None else {
                    "soft_insights": (
                        Path("review") / "insights" / run_id / "insights.json"
                    ).as_posix(),
                    "soft_insight_decisions": (
                        Path("review") / "insights" / run_id / "decisions.json"
                    ).as_posix(),
                }),
            },
        }

# -*- coding: utf-8 -*-
"""Run evidence-bound local AI planning for one frozen conversion job.

This command deliberately stops before candidate approval, version creation, or
publication.  The conversion GeoPackage remains immutable and all generated
artifacts stay below the job's ``design``/``review`` derivative directories.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any, Mapping, Sequence


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cad2gis import local_models  # noqa: E402
from cad2gis.ai_design.planner import AiPlanner, load_planner_config  # noqa: E402
from cad2gis.ai_design.service import AiDesignService  # noqa: E402
from cad2gis.design.workspace import DesignWorkspace  # noqa: E402
from cad2gis.review.workspace import ReviewWorkspace, ReviewWorkspaceError  # noqa: E402


PLANNER_CONFIG = PROJECT_ROOT / "config" / "ai_design" / "planner.yaml"


class CliError(RuntimeError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run local AI-assisted design without approving or publishing candidates."
    )
    parser.add_argument("--job", required=True, help="Frozen conversion job directory")
    parser.add_argument(
        "--gap-id",
        action="append",
        dest="gap_ids",
        help="Explicit gap ID to plan; repeat to select multiple gaps",
    )
    parser.add_argument("--model", default="qwen3:4b", help="Installed Ollama model ID")
    parser.add_argument(
        "--summary",
        help="Optional JSON summary path; it must be outside the conversion job",
    )
    parser.add_argument(
        "--profile",
        help="Optional drawing-scoped design profile YAML",
    )
    return parser


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _job_path(raw: str) -> Path:
    candidate = Path(raw)
    if candidate.is_symlink() or not candidate.is_dir():
        raise CliError("DESIGN_JOB_NOT_FOUND")
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise CliError("DESIGN_JOB_NOT_FOUND") from exc
    if not (resolved / "conversion_manifest.json").is_file():
        raise CliError("DESIGN_JOB_INVALID")
    status_path = resolved / "job.json"
    if status_path.is_file():
        try:
            status = json.loads(status_path.read_text(encoding="utf-8")).get("status")
        except (OSError, UnicodeError, json.JSONDecodeError, AttributeError) as exc:
            raise CliError("DESIGN_JOB_INVALID") from exc
        if status != "completed":
            raise CliError("DESIGN_JOB_NOT_COMPLETED")
    design = resolved / "design"
    review = resolved / "review"
    if design.is_symlink() or review.is_symlink():
        raise CliError("DESIGN_JOB_DERIVATIVE_PATH_UNSAFE")
    return resolved


def _summary_path(raw: str | None, job: Path) -> Path | None:
    if not raw:
        return None
    candidate = Path(raw)
    if candidate.is_symlink():
        raise CliError("SUMMARY_PATH_UNSAFE")
    resolved = candidate.resolve(strict=False)
    if _within(resolved, job):
        raise CliError("SUMMARY_PATH_INSIDE_JOB")
    return resolved


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent.is_symlink():
        raise CliError("SUMMARY_PATH_UNSAFE")
    encoded = json.dumps(
        dict(payload), ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False
    ) + "\n"
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as stream:
            stream.write(encoded)
            temporary_name = stream.name
        os.replace(temporary_name, path)
    finally:
        if temporary_name and Path(temporary_name).exists():
            Path(temporary_name).unlink()


def _review_profile(manifest: Mapping[str, Any]) -> str | None:
    text = json.dumps(manifest, ensure_ascii=False).lower()
    if "indonesia" in text or "gorontalo" in text:
        return "indonesia"
    if "morocco" in text or "aga-al baraka" in text:
        return "morocco"
    return None


def _model_digest(model: str) -> str:
    state = local_models.require_model(model)
    for item in state.get("models", ()):  # pragma: no branch - tiny local catalog
        if item.get("id") == model and item.get("installed"):
            return str(item.get("digest") or "MODEL_DIGEST_NOT_AVAILABLE")
    raise CliError("LOCAL_MODEL_UNAVAILABLE")


def run(
    job: Path,
    gap_ids: Sequence[str],
    model: str,
    *,
    profile_path: Path | None = None,
) -> dict[str, Any]:
    manifest = json.loads(
        (job / "conversion_manifest.json").read_text(encoding="utf-8")
    )
    if not isinstance(manifest, Mapping):
        raise CliError("DESIGN_JOB_INVALID")

    workspace = DesignWorkspace.open(job, profile_path=profile_path)
    source = workspace.fact_gpkg
    before = _sha256(source)

    review_workspace = ReviewWorkspace.open(
        job, profile_name=_review_profile(manifest)
    )
    try:
        review = review_workspace.summary()
        review_reused = True
    except ReviewWorkspaceError as exc:
        if str(exc).partition(":")[0] != "REVIEW_NOT_ANALYZED":
            raise
        review_workspace.analyze("CONVERSION")
        review = review_workspace.summary()
        review_reused = False

    if workspace.inventory_path.is_file():
        design = workspace.summary()
        gaps_reused = True
    else:
        workspace.analyze()
        design = workspace.summary()
        gaps_reused = False

    requested = tuple(dict.fromkeys(str(item).strip() for item in gap_ids if str(item).strip()))
    known = {str(item.get("gap_id")) for item in design.get("gaps", ())}
    if not requested or not set(requested) <= known:
        raise CliError("DESIGN_GAP_NOT_FOUND")

    config = load_planner_config(PLANNER_CONFIG)
    config["model"] = model
    config["model_digest"] = _model_digest(model)
    planner = AiPlanner(config=config)
    planned = AiDesignService.open(workspace).plan(requested, planner)
    ai = AiDesignService.open(workspace).summary(planned.run_id)

    after = _sha256(source)
    if after != before:
        raise CliError("SOURCE_FACTS_CHANGED")
    if ai["actual_model_inference"] is not True:
        raise CliError("LOCAL_MODEL_INFERENCE_NOT_COMPLETED")

    return {
        "schema_version": "1.0",
        "status": "COMPLETED",
        "job": job.name,
        "input_version": design.get("input_version"),
        "selected_gap_ids": list(requested),
        "review": {
            "run_id": review.get("review_run_id"),
            "reused": review_reused,
            "finding_count": len(review.get("findings", ())),
        },
        "gap_inventory": {
            "reused": gaps_reused,
            "count": len(design.get("gaps", ())),
        },
        "ai_run": {
            "run_id": ai["run_id"],
            "status": ai["status"],
            "approvable": ai["approvable"],
            "actual_model_inference": ai["actual_model_inference"],
            "model": ai["model"],
            "model_digest": ai["model_digest"],
            "knowledge_index_digest": ai["knowledge_index_digest"],
            "scenario_ids": ai["scenario_ids"],
            "revision_count": ai["revision_count"],
            "artifact_root": (
                Path("design") / "ai" / "runs" / ai["run_id"]
            ).as_posix(),
        },
        "source_integrity": {
            "gpkg_sha256_before": before,
            "gpkg_sha256_after": after,
            "unchanged": before == after,
        },
        "authority": {
            "candidates_auto_approved": False,
            "design_version_created": False,
            "published": False,
        },
    }


def _error_code(exc: Exception) -> str:
    if isinstance(exc, CliError):
        return exc.code
    code = str(getattr(exc, "code", "") or "").strip()
    if code:
        return code
    candidate = str(exc).partition(":")[0].strip()
    if candidate and candidate.replace("_", "").isalnum() and candidate.upper() == candidate:
        return candidate
    return "AI_DESIGN_CLI_FAILED"


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
        job = _job_path(args.job)
        summary_path = _summary_path(args.summary, job)
        profile = None if not args.profile else Path(args.profile).resolve(strict=True)
        if not args.gap_ids:
            raise CliError("DESIGN_GAP_SELECTION_REQUIRED")
        result = run(job, args.gap_ids, args.model, profile_path=profile)
        if summary_path is not None:
            _write_json(summary_path, result)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0
    except SystemExit:
        raise
    except Exception as exc:  # CLI boundary: emit one stable, path-free JSON error.
        payload = {
            "status": "ERROR",
            "code": _error_code(exc),
            "message": "AI design run did not complete; inspect local logs and inputs.",
        }
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

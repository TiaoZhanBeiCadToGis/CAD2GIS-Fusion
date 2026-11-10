"""Build one read-only-source FiberWeave engineering workspace."""

from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
import sys
from types import MappingProxyType
from uuid import uuid4

import pandas as pd


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cad2gis.design.engineering_scoring import load_candidate_scoring_policy
from cad2gis.design.engineering_workspace import (
    EngineeringWorkspaceError,
    load_engineering_workspace,
    write_engineering_workspace,
)
from cad2gis.design.engineering_workspace_adapter import build_engineering_options
from cad2gis.design.stages import StageContractError
from cad2gis.design.unified_pipeline import (
    UnifiedDesignRequest,
    run_unified_assisted_design,
)
from cad2gis.survey_scenarios import (
    ProjectedSurveyScenario,
    ScenarioError,
    load_full_design_directory,
    load_public_survey_input,
    load_survey_synthesis_policy,
    synthesize_survey_scenario,
    write_survey_scenario_package,
)
from scripts.freeze_design_input import BUSINESS_LAYERS


class WorkspaceCliError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _public_manifest(survey_dir: Path) -> Path:
    root = Path(survey_dir)
    nested = root / "input" / "manifest.json"
    direct = root / "manifest.json"
    if nested.is_file():
        return nested
    if direct.is_file():
        return direct
    raise WorkspaceCliError(
        "CLI_PUBLIC_PACKAGE_INVALID",
        "survey directory must contain one public input manifest",
    )


def _public_gpkg_from_manifest(manifest_path: Path) -> Path:
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        records = [
            record
            for record in payload["files"]
            if isinstance(record, dict) and record.get("role") == "PUBLIC_GIS"
        ]
        if len(records) != 1 or not isinstance(records[0].get("path"), str):
            raise ValueError("missing PUBLIC_GIS")
        relative = Path(records[0]["path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("unsafe PUBLIC_GIS")
        return (manifest_path.parent / relative).resolve(strict=True)
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise WorkspaceCliError(
            "CLI_PUBLIC_PACKAGE_INVALID",
            "public survey manifest does not identify one safe GeoPackage",
        ) from exc


def _parse_generated_at(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise WorkspaceCliError(
            "CLI_GENERATED_AT_INVALID", "generated-at must be ISO-8601"
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise WorkspaceCliError(
            "CLI_GENERATED_AT_INVALID", "generated-at must include a timezone"
        )
    return parsed


def _output_crs(scenario: ProjectedSurveyScenario) -> str | None:
    values = {
        frame.crs.to_string().upper()
        for frame in scenario.public_layers.values()
        if frame.crs is not None
    }
    return next(iter(values)) if len(values) == 1 else None


def _masked_public_scenario(
    survey_dir: Path,
    full_dir: Path,
    scenario_policy: Path,
    source_gpkg: Path,
    *,
    prepare_public_if_missing: bool,
) -> tuple[ProjectedSurveyScenario, str]:
    policy = load_survey_synthesis_policy(scenario_policy)
    source = load_full_design_directory(full_dir, policy)
    expected = synthesize_survey_scenario(source, policy)
    if not Path(survey_dir).exists() and prepare_public_if_missing:
        write_survey_scenario_package(expected, policy, survey_dir)
    manifest_path = _public_manifest(survey_dir)
    public = load_public_survey_input(manifest_path)
    public_gpkg = _public_gpkg_from_manifest(manifest_path)
    selected_source = Path(source_gpkg).resolve(strict=True)
    if _sha256(selected_source) != _sha256(public_gpkg):
        raise WorkspaceCliError(
            "CLI_SOURCE_GPKG_MISMATCH",
            "source GeoPackage is not the public survey payload",
        )
    if (
        public.scenario_id != expected.scenario_id
        or public.profile_id != expected.profile_id
        or public.semantic_digest != expected.semantic_digest
    ):
        raise WorkspaceCliError(
            "CLI_PUBLIC_SCENARIO_MISMATCH",
            "public survey package does not match the masked scenario",
        )
    imb = public.layers["IMB"]
    if "BPE_CODE" in imb.columns:
        leaked = imb["BPE_CODE"].dropna().astype(str).str.strip().ne("").any()
        if bool(leaked):
            raise WorkspaceCliError(
                "CLI_PUBLIC_TRUTH_LEAKAGE",
                "IMB.BPE_CODE must be masked before assisted design",
            )
    masked_fields = tuple(sorted(policy.masked_fields))
    if "IMB.BPE_CODE" not in masked_fields:
        raise WorkspaceCliError(
            "CLI_PUBLIC_TRUTH_LEAKAGE",
            "scenario policy must mask IMB.BPE_CODE",
        )

    # Only the validated public projection crosses into the design request.
    # Hidden layers are deliberately replaced with schema-only empty frames.
    public_layers = MappingProxyType(
        {layer: public.layers[layer].copy(deep=True) for layer in BUSINESS_LAYERS}
    )
    hidden_layers = MappingProxyType(
        {
            layer: public.layers[layer].iloc[0:0].copy(deep=True)
            for layer in BUSINESS_LAYERS
        }
    )
    scenario = ProjectedSurveyScenario(
        scenario_id=public.scenario_id,
        profile_id=public.profile_id,
        random_seed=policy.random_seed,
        public_layers=public_layers,
        hidden_layers=hidden_layers,
        evidence=public.evidence,
        correspondences=(),
        masked_fields=masked_fields,
        source_fingerprints=MappingProxyType(
            {"PUBLIC_SURVEY_GPKG": _sha256(public_gpkg)}
        ),
        semantic_digest=public.semantic_digest,
        transformations=expected.transformations,
    )
    return scenario, _sha256(selected_source)


def build_workspace(args: argparse.Namespace) -> dict[str, object]:
    generated_at = _parse_generated_at(args.generated_at)
    scenario, source_before = _masked_public_scenario(
        args.survey_dir,
        args.full_dir,
        args.scenario_policy,
        args.source_gpkg,
        prepare_public_if_missing=args.prepare_public_if_missing,
    )
    request = UnifiedDesignRequest(
        args.project_id,
        scenario,
        args.config_root,
        generated_at,
    )
    result = run_unified_assisted_design(request)
    scoring_policy = load_candidate_scoring_policy(args.scoring_policy)
    options = build_engineering_options(result, scoring_policy)
    imb = scenario.public_layers["IMB"]
    demand = pd.to_numeric(imb["NB_LOC_TOT"], errors="coerce")
    rankings = [
        {
            "option_key": option.candidate_package.option_key,
            "rank": option.scorecard.rank,
            "score": option.scorecard.total_score,
            "engineering_eligible": option.scorecard.engineering_eligible,
        }
        for option in sorted(
            options,
            key=lambda item: (
                item.scorecard.rank is None,
                item.scorecard.rank or 0,
                item.candidate_package.option_key,
            ),
        )
    ]
    output = Path(args.output_dir).absolute()
    if output.exists() or output.is_symlink():
        raise WorkspaceCliError(
            "CLI_OUTPUT_EXISTS", "workspace output already exists"
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = output.parent / f".{output.name}.build-{uuid4().hex}"
    try:
        write_engineering_workspace(
            result,
            options,
            args.source_gpkg,
            staging,
            output_crs=_output_crs(scenario),
            generated_at=generated_at,
        )
        source_after = _sha256(Path(args.source_gpkg))
        if source_before != source_after:
            raise WorkspaceCliError(
                "CLI_SOURCE_CHANGED", "public source changed while building workspace"
            )
        staging.rename(output)
    except Exception:
        if (
            staging.exists()
            and staging.parent == output.parent
            and staging.name.startswith(f".{output.name}.build-")
        ):
            shutil.rmtree(staging)
        raise
    workspace = load_engineering_workspace(output, writable=True)
    return {
        "ok": True,
        "workspace_id": workspace.workspace_id,
        "workspace_path": str(workspace.path.resolve()),
        "project_id": workspace.project_id,
        "scenario_id": workspace.scenario_id,
        "premise_count": len(imb),
        "demand_total": int(demand.sum()),
        "option_count": len(options),
        "rankings": rankings,
        "source_sha256": source_after,
        "input_boundary": "PUBLIC_SURVEY_ONLY",
        "publication_status": "NOT_PUBLISHED",
        "construction_grade": False,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--survey-dir", type=Path, required=True)
    parser.add_argument("--full-dir", type=Path, required=True)
    parser.add_argument("--scenario-policy", type=Path, required=True)
    parser.add_argument("--config-root", type=Path, required=True)
    parser.add_argument("--scoring-policy", type=Path, required=True)
    parser.add_argument("--source-gpkg", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--generated-at", required=True)
    parser.add_argument(
        "--prepare-public-if-missing",
        action="store_true",
        help=(
            "Create the masked public survey package at --survey-dir when it "
            "does not yet exist; hidden truth remains outside the workspace."
        ),
    )
    return parser


def _print(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False))


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = _parser().parse_args(argv)
    try:
        _print(build_workspace(args))
        return 0
    except WorkspaceCliError as exc:
        _print({"ok": False, "error": {"code": exc.code, "message": str(exc)}})
        return 2
    except (ScenarioError, StageContractError, EngineeringWorkspaceError) as exc:
        _print(
            {
                "ok": False,
                "error": {
                    "code": getattr(exc, "code", "CLI_BUILD_FAILED"),
                    "message": str(exc),
                },
            }
        )
        return 2
    except (FileNotFoundError, OSError, ValueError, TypeError) as exc:
        _print(
            {
                "ok": False,
                "error": {
                    "code": "CLI_BUILD_FAILED",
                    "message": str(exc),
                },
            }
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

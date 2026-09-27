"""Inspect, build and evaluate reproducible survey-before-design scenarios."""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from dataclasses import asdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cad2gis.survey_scenarios import (
    ScenarioError,
    evaluate_completed_design,
    inventory_source_pair,
    load_full_design_source,
    load_source_pair,
    load_survey_scenario_policy,
    load_survey_synthesis_policy,
    project_source_pair,
    require_valid_scenario,
    require_valid_synthesized_scenario,
    synthesize_survey_scenario,
    write_survey_scenario_package,
)


def _write_json_atomic(path: Path, payload: object) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.parent / f".{target.name}.tmp-{uuid.uuid4().hex}"
    try:
        temporary.write_text(
            json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
                allow_nan=False,
            )
            + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            temporary.unlink()


def _print_json(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False))


def run_inspect(
    survey_dir: Path,
    full_dir: Path,
    policy_path: Path,
    output: Path,
) -> dict[str, object]:
    policy = load_survey_scenario_policy(policy_path)
    inventory = inventory_source_pair(load_source_pair(survey_dir, full_dir, policy))
    payload: dict[str, object] = {
        "scenario_id": policy.scenario_id,
        "profile_id": policy.profile_id,
        "survey_counts": dict(inventory.survey_counts),
        "full_counts": dict(inventory.full_counts),
        "fields": {layer: list(fields) for layer, fields in inventory.fields.items()},
        "crs": inventory.crs,
        "shared_codes": dict(inventory.shared_codes),
        "source_hashes": {
            logical: fingerprint.sha256
            for logical, fingerprint in inventory.fingerprints.items()
        },
    }
    _write_json_atomic(output, payload)
    return payload


def run_build(
    survey_dir: Path,
    full_dir: Path,
    policy_path: Path,
    output_dir: Path,
) -> dict[str, object]:
    policy = load_survey_scenario_policy(policy_path)
    pair = load_source_pair(survey_dir, full_dir, policy)
    scenario = project_source_pair(pair, policy)
    report = require_valid_scenario(scenario, policy)
    write_survey_scenario_package(scenario, policy, output_dir)
    return {
        "scenario_id": scenario.scenario_id,
        "profile_id": scenario.profile_id,
        "semantic_digest": scenario.semantic_digest,
        "public_counts": report.public_counts,
        "masked_fields": list(scenario.masked_fields),
    }


def run_evaluate(
    package_root: Path,
    result_gpkg: Path,
    output: Path,
) -> dict[str, object]:
    package = Path(package_root).resolve()
    result = Path(result_gpkg).resolve()
    hidden_root = (package / "hidden_truth").resolve()
    if result.is_relative_to(hidden_root):
        raise ScenarioError(
            "EVALUATION_RESULT_UNSAFE",
            "evaluation result must not be stored inside hidden_truth",
        )
    report = evaluate_completed_design(result, package)
    payload = asdict(report)
    _write_json_atomic(output, payload)
    return payload


def run_synthesize(
    full_gpkg: Path,
    policy_path: Path,
    style_dir: Path,
    qgz_template: Path,
    output_dir: Path,
) -> dict[str, object]:
    policy = load_survey_synthesis_policy(policy_path)
    source = load_full_design_source(full_gpkg, policy)
    scenario = synthesize_survey_scenario(source, policy)
    report = require_valid_synthesized_scenario(scenario, policy)
    write_survey_scenario_package(
        scenario,
        policy,
        output_dir,
        style_dir=style_dir,
        qgz_template=qgz_template,
    )
    return {
        "scenario_id": scenario.scenario_id,
        "semantic_digest": scenario.semantic_digest,
        "public_counts": report.public_counts,
        "artifacts": [
            "survey_input.gpkg",
            "Shape",
            f"{scenario.scenario_id}.qgz",
        ],
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    inspect_parser = subparsers.add_parser("inspect", help="inventory paired survey/full sources")
    inspect_parser.add_argument("--survey-dir", type=Path, required=True)
    inspect_parser.add_argument("--full-dir", type=Path, required=True)
    inspect_parser.add_argument("--policy", type=Path, required=True)
    inspect_parser.add_argument("--output", type=Path, required=True)

    build_parser = subparsers.add_parser("build", help="build an isolated scenario package")
    build_parser.add_argument("--survey-dir", type=Path, required=True)
    build_parser.add_argument("--full-dir", type=Path, required=True)
    build_parser.add_argument("--policy", type=Path, required=True)
    build_parser.add_argument("--output-dir", type=Path, required=True)

    synthesize_parser = subparsers.add_parser(
        "synthesize",
        help="synthesize a portable survey package from a complete-design GeoPackage",
    )
    synthesize_parser.add_argument("--full-gpkg", type=Path, required=True)
    synthesize_parser.add_argument("--policy", type=Path, required=True)
    synthesize_parser.add_argument("--style-dir", type=Path, required=True)
    synthesize_parser.add_argument("--qgz-template", type=Path, required=True)
    synthesize_parser.add_argument("--output-dir", type=Path, required=True)

    evaluate_parser = subparsers.add_parser("evaluate", help="evaluate a completed design")
    evaluate_parser.add_argument("--package", type=Path, required=True)
    evaluate_parser.add_argument("--result-gpkg", type=Path, required=True)
    evaluate_parser.add_argument("--output", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "inspect":
            result = run_inspect(args.survey_dir, args.full_dir, args.policy, args.output)
        elif args.command == "build":
            result = run_build(args.survey_dir, args.full_dir, args.policy, args.output_dir)
        elif args.command == "synthesize":
            result = run_synthesize(
                args.full_gpkg,
                args.policy,
                args.style_dir,
                args.qgz_template,
                args.output_dir,
            )
        else:
            result = run_evaluate(args.package, args.result_gpkg, args.output)
        _print_json({"ok": True, **result})
        return 0 if result.get("eligible", True) else 2
    except ScenarioError as exc:
        _print_json(
            {
                "ok": False,
                "error": {
                    "code": exc.code,
                    "message": str(exc),
                    "context": exc.context,
                },
            }
        )
        return 2
    except FileNotFoundError as exc:
        _print_json(
            {
                "ok": False,
                "error": {
                    "code": "CLI_FILE_NOT_FOUND",
                    "message": str(exc),
                    "context": {},
                },
            }
        )
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pyogrio
from shapely.geometry import LineString, Point

from cad2gis.design.engineering_workspace import load_engineering_workspace
from cad2gis.survey_scenarios import (
    load_full_design_directory,
    load_survey_synthesis_policy,
    synthesize_survey_scenario,
    write_survey_scenario_package,
)
from tests.survey_scenarios.test_eja02_scenarios import _eja02_like_source


PROJECT_ROOT = Path(__file__).resolve().parents[2]
REPOSITORY_ROOT = PROJECT_ROOT.parent
SCRIPT = PROJECT_ROOT / "scripts" / "build_engineering_workspace.py"
PYTHON = Path(sys.executable)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _inputs(tmp_path: Path) -> tuple[Path, Path, Path]:
    source = _eja02_like_source()
    points = [
        Point(-8.5337, 33.22),
        Point(-8.5298, 33.22),
        Point(-8.5294, 33.22),
        Point(-8.5298, 33.219),
        Point(-8.5298, 33.221),
    ]
    ptech = source.layers["PTECH"]
    ptech.loc[:, "STATUT"] = "PLANIFIE"
    ptech.loc[ptech.index[:5], "STATUT"] = "DEPLOYE"
    ptech.loc[ptech.index[:5], "TYPE"] = "CHAMBRE"
    ptech.loc[ptech.index[:5], "geometry"] = points
    infra = source.layers["INFRASTRUCTURE"]
    infra.loc[:, "STATUT"] = "PLANIFIE"
    infra.loc[infra.index[:4], "STATUT"] = "DEPLOYE"
    infra.loc[infra.index[:4], "ORIGINE"] = [
        "PT-001",
        "PT-002",
        "PT-002",
        "PT-002",
    ]
    infra.loc[infra.index[:4], "EXTREMITE"] = [
        "PT-002",
        "PT-003",
        "PT-004",
        "PT-005",
    ]
    infra.loc[infra.index[:4], "geometry"] = [
        LineString([points[0], points[1]]),
        LineString([points[1], points[2]]),
        LineString([points[1], points[3]]),
        LineString([points[1], points[4]]),
    ]
    policy_path = PROJECT_ROOT / "config" / "survey_scenarios" / "eja02_reuse.yaml"
    policy = load_survey_synthesis_policy(policy_path)
    full_dir = tmp_path / "full"
    full_dir.mkdir()
    for layer, frame in source.layers.items():
        pyogrio.write_dataframe(
            frame,
            full_dir / f"{layer}.shp",
            driver="ESRI Shapefile",
            encoding="UTF-8",
        )
    reloaded = load_full_design_directory(full_dir, policy)
    scenario = synthesize_survey_scenario(reloaded, policy)
    survey_package = tmp_path / "survey-package"
    write_survey_scenario_package(scenario, policy, survey_package)
    return survey_package, full_dir, survey_package / "input" / "survey_input.gpkg"


def _command(
    survey_package: Path,
    full_dir: Path,
    source_gpkg: Path,
    output_dir: Path,
) -> list[str]:
    return [
        str(PYTHON),
        str(SCRIPT),
        "--project-id",
        "EJA02-MRJ02",
        "--survey-dir",
        str(survey_package),
        "--full-dir",
        str(full_dir),
        "--scenario-policy",
        str(PROJECT_ROOT / "config" / "survey_scenarios" / "eja02_reuse.yaml"),
        "--config-root",
        str(PROJECT_ROOT / "config"),
        "--scoring-policy",
        str(PROJECT_ROOT / "config" / "design" / "eja02_candidate_scoring_v1.yaml"),
        "--source-gpkg",
        str(source_gpkg),
        "--output-dir",
        str(output_dir),
        "--generated-at",
        "2026-10-12T14:00:00+08:00",
    ]


def test_cli_builds_reproducible_multi_option_workspace_without_mutating_source(
    tmp_path: Path,
) -> None:
    survey, full, source_gpkg = _inputs(tmp_path)
    output = tmp_path / "workspace"
    before = _sha256(source_gpkg)

    completed = subprocess.run(
        _command(survey, full, source_gpkg, output),
        cwd=REPOSITORY_ROOT,
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr or completed.stdout
    summary = json.loads(completed.stdout)
    assert summary["ok"] is True
    assert summary["project_id"] == "EJA02-MRJ02"
    assert summary["premise_count"] == 47
    assert summary["demand_total"] == 804
    assert summary["option_count"] >= 2
    assert len(summary["rankings"]) == summary["option_count"]
    assert summary["workspace_path"] == str(output.resolve())
    assert _sha256(source_gpkg) == before == summary["source_sha256"]
    loaded = load_engineering_workspace(output, writable=False)
    assert loaded.workspace_id == summary["workspace_id"]
    assert len(loaded.options) == summary["option_count"]


def test_cli_rejects_non_public_source_with_stable_error_and_no_partial_output(
    tmp_path: Path,
) -> None:
    survey, full, _ = _inputs(tmp_path)
    hidden_gpkg = survey / "hidden_truth" / "full_design.gpkg"
    output = tmp_path / "must-not-exist"

    completed = subprocess.run(
        _command(survey, full, hidden_gpkg, output),
        cwd=REPOSITORY_ROOT,
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=False,
    )

    assert completed.returncode == 2
    payload = json.loads(completed.stdout)
    assert payload == {
        "ok": False,
        "error": {
            "code": "CLI_SOURCE_GPKG_MISMATCH",
            "message": "source GeoPackage is not the public survey payload",
        },
    }
    assert not output.exists()

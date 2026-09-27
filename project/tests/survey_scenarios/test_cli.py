from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cad2gis.survey_scenarios import write_survey_scenario_package

PROJECT_ROOT = Path(__file__).parents[2]

def _last_json(capsys) -> dict[str, object]:
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    return json.loads(lines[-1])


def test_script_can_run_directly_outside_project_directory(tmp_path) -> None:
    completed = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "scripts/survey_scenario.py"), "--help"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert "inspect" in completed.stdout


def test_inspect_cli_writes_inventory(tmp_path, source_pair, policy_path, capsys) -> None:
    from scripts.survey_scenario import main

    output = tmp_path / "inventory.json"
    code = main(
        [
            "inspect",
            "--survey-dir",
            str(source_pair.survey),
            "--full-dir",
            str(source_pair.full),
            "--policy",
            str(policy_path),
            "--output",
            str(output),
        ]
    )

    assert code == 0
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["survey_counts"]["IMB"] == 2
    assert payload["full_counts"]["SITE"] == 2
    assert payload["fields"]["IMB"][0] == "CODE"
    assert payload["crs"] == "EPSG:4326"
    assert "survey/IMB.shp" in payload["source_hashes"]
    assert _last_json(capsys)["ok"] is True


def test_build_cli_creates_package_and_compact_summary(
    tmp_path, source_pair, policy_path, capsys
) -> None:
    from scripts.survey_scenario import main

    output = tmp_path / "scenario"
    code = main(
        [
            "build",
            "--survey-dir",
            str(source_pair.survey),
            "--full-dir",
            str(source_pair.full),
            "--policy",
            str(policy_path),
            "--output-dir",
            str(output),
        ]
    )

    summary = _last_json(capsys)
    assert code == 0
    assert summary["scenario_id"] == "fixture"
    assert summary["semantic_digest"]
    assert summary["public_counts"]["IMB"] == 2
    assert summary["masked_fields"] == ["IMB.BPE_CODE"]
    assert (output / "input" / "survey_input.gpkg").is_file()


def test_evaluate_cli_hides_truth_paths(tmp_path, projected, policy, capsys) -> None:
    from scripts.survey_scenario import main

    package = tmp_path / "scenario"
    write_survey_scenario_package(projected, policy, package)
    result = tmp_path / "result.gpkg"
    shutil.copy2(package / "hidden_truth" / "full_design.gpkg", result)
    output = tmp_path / "report.json"

    code = main(
        [
            "evaluate",
            "--package",
            str(package),
            "--result-gpkg",
            str(result),
            "--output",
            str(output),
        ]
    )
    stdout = capsys.readouterr().out
    report = json.loads(output.read_text(encoding="utf-8"))

    assert code == 0
    assert report["eligible"] is True
    assert report["hard_failures"] == []
    assert "hidden_truth" not in stdout
    assert "hidden_truth" not in output.read_text(encoding="utf-8")


def test_existing_build_output_returns_stable_error(
    tmp_path, source_pair, policy_path, capsys
) -> None:
    from scripts.survey_scenario import main

    output = tmp_path / "scenario"
    output.mkdir()
    code = main(
        [
            "build",
            "--survey-dir",
            str(source_pair.survey),
            "--full-dir",
            str(source_pair.full),
            "--policy",
            str(policy_path),
            "--output-dir",
            str(output),
        ]
    )
    assert code != 0
    assert _last_json(capsys)["error"]["code"] == "PACKAGE_EXISTS"


def test_invalid_policy_returns_stable_error(tmp_path, source_pair, capsys) -> None:
    from scripts.survey_scenario import main

    policy_path = tmp_path / "invalid.yaml"
    policy_path.write_text("unexpected: true\n", encoding="utf-8")
    code = main(
        [
            "inspect",
            "--survey-dir",
            str(source_pair.survey),
            "--full-dir",
            str(source_pair.full),
            "--policy",
            str(policy_path),
            "--output",
            str(tmp_path / "inventory.json"),
        ]
    )
    assert code != 0
    assert _last_json(capsys)["error"]["code"] in {"POLICY_UNKNOWN_KEY", "POLICY_VALUE_INVALID"}


def test_missing_source_returns_stable_error(tmp_path, source_pair, policy_path, capsys) -> None:
    from scripts.survey_scenario import main

    code = main(
        [
            "inspect",
            "--survey-dir",
            str(tmp_path / "missing"),
            "--full-dir",
            str(source_pair.full),
            "--policy",
            str(policy_path),
            "--output",
            str(tmp_path / "inventory.json"),
        ]
    )
    assert code != 0
    assert _last_json(capsys)["error"]["code"] == "SOURCE_LAYER_MISSING"


def test_validation_failure_returns_stable_error(
    tmp_path, source_pair, policy_payload_data, capsys
) -> None:
    from scripts.survey_scenario import main

    payload = policy_payload_data
    payload["demand_rule"]["expected_total"] = 999
    policy_path = tmp_path / "wrong-demand.yaml"
    policy_path.write_text(json.dumps(payload), encoding="utf-8")
    code = main(
        [
            "build",
            "--survey-dir",
            str(source_pair.survey),
            "--full-dir",
            str(source_pair.full),
            "--policy",
            str(policy_path),
            "--output-dir",
            str(tmp_path / "scenario"),
        ]
    )
    assert code != 0
    assert _last_json(capsys)["error"]["code"] == "SCENARIO_VALIDATION_FAILED"


def test_evaluation_result_inside_hidden_truth_is_rejected(
    tmp_path, projected, policy, capsys
) -> None:
    from scripts.survey_scenario import main

    package = tmp_path / "scenario"
    write_survey_scenario_package(projected, policy, package)
    result = package / "hidden_truth" / "full_design.gpkg"
    code = main(
        [
            "evaluate",
            "--package",
            str(package),
            "--result-gpkg",
            str(result),
            "--output",
            str(tmp_path / "report.json"),
        ]
    )
    assert code != 0
    assert _last_json(capsys)["error"]["code"] == "EVALUATION_RESULT_UNSAFE"


def test_missing_evaluation_result_returns_stable_json(
    tmp_path, projected, policy, capsys
) -> None:
    from scripts.survey_scenario import main

    package = tmp_path / "scenario"
    write_survey_scenario_package(projected, policy, package)
    code = main(
        [
            "evaluate",
            "--package",
            str(package),
            "--result-gpkg",
            str(tmp_path / "missing.gpkg"),
            "--output",
            str(tmp_path / "report.json"),
        ]
    )

    assert code != 0
    assert _last_json(capsys)["error"]["code"] == "EVALUATION_RESULT_INVALID"

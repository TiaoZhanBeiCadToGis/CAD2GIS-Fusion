from __future__ import annotations

import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from cad2gis.survey_scenarios import write_survey_scenario_package

PROJECT_ROOT = Path(__file__).parents[2]


def _synthesis_inputs(tmp_path: Path, projected) -> tuple[Path, Path, Path]:
    from cad2gis.survey_scenarios.writers import _write_geopackage
    from scripts.freeze_design_input import BUSINESS_LAYERS

    layers = {layer: frame.copy(deep=True) for layer, frame in projected.hidden_layers.items()}
    layers["IMB"]["TYPE_CLIENT"] = "RESIDENTIEL"
    layers["IMB"]["RACCORDEMENT"] = "AERIEN"
    layers["IMB"]["QUARTIER"] = None
    layers["IMB"]["NB_ETAGE"] = None
    full_gpkg = tmp_path / "full.gpkg"
    _write_geopackage(full_gpkg, layers)

    style_dir = tmp_path / "styles"
    style_dir.mkdir()
    for layer in BUSINESS_LAYERS:
        (style_dir / f"{layer}.qml").write_text(f"<qml layer='{layer}'/>", encoding="utf-8")
        (style_dir / f"{layer}.qmd").write_text(f"<qmd layer='{layer}'/>", encoding="utf-8")
    qgz = tmp_path / "template.qgz"
    qgs = "<qgis projectname='Old'><title>Old</title><projectlayers>" + "".join(
        f"<maplayer><id>{layer}</id><datasource>./{layer}.shp</datasource></maplayer>"
        for layer in BUSINESS_LAYERS
    ) + "</projectlayers></qgis>"
    with zipfile.ZipFile(qgz, "w") as archive:
        archive.writestr("old.qgs", qgs)
    return full_gpkg, style_dir, qgz


def _synthesis_policy(tmp_path: Path, *, expected_imb: int = 2) -> Path:
    from scripts.freeze_design_input import BUSINESS_LAYERS

    counts = {layer: 1 for layer in BUSINESS_LAYERS}
    counts.update(SITE=2, IMB=expected_imb)
    actions = {layer: "EMPTY_SCHEMA" for layer in BUSINESS_LAYERS}
    actions.update(SITE="COPY_SOURCE", IMB="COPY_SOURCE")
    payload = {
        "schema_version": "1.0",
        "policy_version": "1.0.0",
        "scenario_id": "synthesis_fixture",
        "profile_id": "fixture_homepass",
        "variant": "MINIMAL",
        "premise_model": "HOMEPASS_FAT",
        "random_seed": 91,
        "expected_full_counts": counts,
        "public_layer_actions": actions,
        "masked_fields": ["IMB.BPE_CODE"],
        "demand": {
            "strategy": "PRESERVE_HOMEPASS",
            "residential_tiers": [],
            "commercial_every": 0,
            "floors_divisor": 1,
            "access_mode": "AERIEN",
        },
        "survey_register": {
            "strategy": "HOMEPASS_SITE_REGISTER",
            "fixed_fields": {},
            "applicable_fields": ["QUARTIER", "NB_ETAGE"],
            "unresolved_fields": [],
            "not_applicable_fields": [],
            "frontage_labels": [],
            "district_labels": ["DISTRICT-1", "DISTRICT-2"],
            "footprint_field": "BUILDING_FOOTPRINT_WKT",
        },
        "resources": None,
        "degradation": None,
        "output": {"project_title": "Synthesis fixture"},
    }
    path = tmp_path / f"policy-{expected_imb}.yaml"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path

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


def test_synthesize_cli_creates_three_formats_and_compact_summary(
    tmp_path, projected, capsys
) -> None:
    from scripts.survey_scenario import main

    full, styles, qgz = _synthesis_inputs(tmp_path, projected)
    policy = _synthesis_policy(tmp_path)
    output = tmp_path / "scenario"
    code = main(
        [
            "synthesize",
            "--full-gpkg", str(full),
            "--policy", str(policy),
            "--style-dir", str(styles),
            "--qgz-template", str(qgz),
            "--output-dir", str(output),
        ]
    )

    summary = _last_json(capsys)
    assert code == 0
    assert set(summary) == {"ok", "scenario_id", "semantic_digest", "public_counts", "artifacts"}
    assert summary["scenario_id"] == "synthesis_fixture"
    assert summary["public_counts"]["IMB"] == 2
    assert set(summary["artifacts"]) == {
        "survey_input.gpkg",
        "Shape",
        "synthesis_fixture.qgz",
    }
    assert "hidden_truth" not in json.dumps(summary)
    assert (output / "input" / "survey_input.gpkg").is_file()
    assert (output / "input" / "Shape" / "SITE.shp").is_file()
    assert (output / "input" / "Shape" / "synthesis_fixture.qgz").is_file()


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ("count", "SYNTHESIS_COUNT_MISMATCH"),
        ("style", "PORTABLE_STYLE_MISSING"),
        ("qgz", "QGIS_TEMPLATE_UNSAFE"),
        ("destination", "PACKAGE_EXISTS"),
    ],
)
def test_synthesize_cli_returns_stable_errors(tmp_path, projected, capsys, failure, expected) -> None:
    from scripts.survey_scenario import main

    full, styles, qgz = _synthesis_inputs(tmp_path, projected)
    policy = _synthesis_policy(tmp_path, expected_imb=3 if failure == "count" else 2)
    output = tmp_path / "scenario"
    if failure == "style":
        (styles / "SITE.qmd").unlink()
    elif failure == "qgz":
        with zipfile.ZipFile(qgz, "w") as archive:
            archive.writestr(
                "unsafe.qgs",
                "<qgis><title>Old</title><projectlayers>"
                "<maplayer><datasource>C:/private/SITE.shp</datasource></maplayer>"
                "</projectlayers></qgis>",
            )
    elif failure == "destination":
        output.mkdir()

    code = main(
        [
            "synthesize",
            "--full-gpkg", str(full),
            "--policy", str(policy),
            "--style-dir", str(styles),
            "--qgz-template", str(qgz),
            "--output-dir", str(output),
        ]
    )
    summary = _last_json(capsys)

    assert code != 0
    assert summary["error"]["code"] == expected
    assert "hidden_truth" not in json.dumps(summary)


def test_tracked_real_scenario_baseline_matches_six_policies_without_payloads() -> None:
    from cad2gis.survey_scenarios import load_survey_synthesis_policy

    baseline_path = PROJECT_ROOT / "config" / "baselines" / "morocco_indonesia_survey_scenarios.json"
    policy_root = PROJECT_ROOT / "config" / "survey_scenarios"
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    names = (
        "morocco_aga_minimal",
        "morocco_aga_reuse",
        "morocco_aga_conflict",
        "indonesia_gorontalo_minimal",
        "indonesia_gorontalo_reuse",
        "indonesia_gorontalo_conflict",
    )
    policies = [load_survey_synthesis_policy(policy_root / f"{name}.yaml") for name in names]

    assert set(baseline["scenarios"]) == {policy.scenario_id for policy in policies}
    assert len({policy.random_seed for policy in policies}) == 6
    for policy in policies:
        record = baseline["scenarios"][policy.scenario_id]
        assert record["profile_id"] == policy.profile_id
        assert record["variant"] == policy.variant.value
        assert record["premise_model"] == policy.premise_model.value
        assert record["policy_version"] == policy.policy_version
        assert record["random_seed"] == policy.random_seed
        assert record["full_counts"] == dict(policy.expected_full_counts)
        assert record["qgis_smoke"] == {"business_layers": 8, "invalid_layers": 0}
        assert all(not Path(name).is_absolute() for name in record["source_fingerprints"])
        assert record["survey_register"] == {
            "strategy": policy.survey_register.strategy,
            "applicable_field_count": len(policy.survey_register.applicable_fields),
            "unresolved_fields": list(policy.survey_register.unresolved_fields),
            "not_applicable_fields": list(policy.survey_register.not_applicable_fields),
        }
        assert record["public_artifacts"] == [
            "demand_register.csv",
            "imb_survey_register.csv",
            "survey_context.json",
            "survey_input.gpkg",
            "Shape",
        ]
        assert record["field_completeness"]["BPE_CODE"] == 0
        assert record["field_completeness"]["QUARTIER"] == record["public_counts"]["IMB"]

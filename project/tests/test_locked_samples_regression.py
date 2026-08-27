import json

from pathlib import Path

from scripts.run_regression_suite import (
    build_rebuild_command,
    select_regression_evidence_gpkg,
    write_report_bundle,
)


def test_report_bundle_writes_machine_and_human_summaries(tmp_path):
    results = {
        "morocco": {
            "ready": True,
            "summary": {"PASS": 28, "REGRESSION": 0, "IMPROVEMENT": 0, "UNREVIEWED": 87, "NOT_APPLICABLE": 0, "DATA_ERROR": 0},
            "details": [],
        },
        "indonesia": {
            "ready": False,
            "summary": {"PASS": 20, "REGRESSION": 3, "IMPROVEMENT": 0, "UNREVIEWED": 10, "NOT_APPLICABLE": 0, "DATA_ERROR": 0},
            "details": [{"status": "REGRESSION", "stable_key": "i|object|BOITE|A", "message": "missing"}],
        },
    }

    summary = write_report_bundle(results, tmp_path)

    assert summary["ready"] is False
    assert summary["totals"]["REGRESSION"] == 3
    saved = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    markdown = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert saved == summary
    assert "i|object|BOITE|A" in markdown
    assert (tmp_path / "morocco.json").is_file()
    assert (tmp_path / "indonesia.json").is_file()


def test_deferred_indonesia_diagnostics_do_not_block_morocco_gate(tmp_path):
    results = {
        "morocco": {
            "ready": True,
            "summary": {"PASS": 28, "REGRESSION": 0, "IMPROVEMENT": 0, "UNREVIEWED": 87, "NOT_APPLICABLE": 0, "DATA_ERROR": 0},
            "details": [],
        },
        "indonesia": {
            "ready": False,
            "summary": {"PASS": 39, "REGRESSION": 15, "IMPROVEMENT": 0, "UNREVIEWED": 232, "NOT_APPLICABLE": 0, "DATA_ERROR": 0},
            "details": [{"status": "REGRESSION", "stable_key": "i|topology|A", "message": "deferred"}],
        },
    }

    summary = write_report_bundle(results, tmp_path, blocking_countries={"morocco"})

    assert summary["ready"] is True
    assert summary["countries"]["morocco"]["blocking"] is True
    assert summary["countries"]["indonesia"]["blocking"] is False
    assert "diagnostic only" in (tmp_path / "summary.md").read_text(encoding="utf-8")


def test_morocco_full_rebuild_command_uses_fixed_input_profile_and_crs(tmp_path):
    project = Path("C:/repo/project")
    profile = {
        "fixed_cad": "data/cad_input/AGA.dwg",
        "project_profile": "config/templates/AGA.xlsx",
        "source_epsg": 26192,
        "target_epsg": 4326,
    }

    command = build_rebuild_command(project, "python.exe", "morocco", profile, tmp_path)

    assert command[:3] == ["python.exe", "-m", "cad2gis"]
    assert command[command.index("-i") + 1] == str(project / "data/cad_input/AGA.dwg")
    assert command[command.index("--project-profile") + 1] == str(project / "config/templates/AGA.xlsx")
    assert command[command.index("--source-epsg") + 1] == "26192"
    assert command[command.index("--target-epsg") + 1] == "4326"


def test_regression_prefers_audit_sidecar_but_supports_legacy_delivery(tmp_path):
    delivery_dir = tmp_path / "gpkg"
    audit_dir = tmp_path / "audit"
    delivery_dir.mkdir()
    audit_dir.mkdir()
    delivery = delivery_dir / "morocco.gpkg"
    audit = audit_dir / "morocco-audit.gpkg"
    delivery.touch()

    assert select_regression_evidence_gpkg(delivery) == delivery

    audit.touch()

    assert select_regression_evidence_gpkg(delivery) == audit

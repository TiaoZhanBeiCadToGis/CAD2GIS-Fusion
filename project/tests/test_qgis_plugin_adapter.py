from __future__ import annotations

from pathlib import Path
import sys

from qgis_plugin.tracenet_cad2gis.adapter import (
    PluginConversionRequest, WorkerBackend, build_worker_command,
)
from qgis_plugin.tracenet_cad2gis.bootstrap import resolve_engine_root
from qgis_plugin.tracenet_cad2gis.demo_data import ensure_demo_dxf
from qgis_plugin.tracenet_cad2gis.quality import build_quality_snapshot
from qgis_plugin.tracenet_cad2gis.runtime import default_worker_python


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_plugin_resolves_repository_engine_root():
    assert resolve_engine_root(str(PROJECT_ROOT)) == PROJECT_ROOT


def test_worker_command_preserves_unknown_crs_as_absent(tmp_path):
    input_path = tmp_path / "drawing.dxf"
    input_path.write_text("0\nEOF\n", encoding="ascii")
    request = PluginConversionRequest(
        input_path=str(input_path),
        output_dir=str(tmp_path / "out"),
        python_executable=sys.executable,
        engine_root=str(PROJECT_ROOT),
    )
    command, root = build_worker_command(request)
    assert root == PROJECT_ROOT
    assert "--source-epsg" not in command
    assert "--target-epsg" not in command
    assert command[:3] == [str(Path(sys.executable).resolve()), "-m", "services.worker_cli"]


def test_worker_command_passes_only_explicit_evidence_options(tmp_path):
    input_path = tmp_path / "drawing.dwg"
    input_path.write_bytes(b"AC1032")
    profile = tmp_path / "drawing.yaml"
    profile.write_text("profile: test\n", encoding="utf-8")
    command, _ = build_worker_command(PluginConversionRequest(
        input_path=str(input_path),
        output_dir=str(tmp_path / "out"),
        python_executable=sys.executable,
        engine_root=str(PROJECT_ROOT),
        semantic_profile=str(profile),
        source_epsg=26192,
        target_epsg=4326,
        enable_llm=True,
    ))
    assert command[command.index("--source-epsg") + 1] == "26192"
    assert command[command.index("--target-epsg") + 1] == "4326"
    assert command[command.index("--semantic-profile") + 1] == str(profile)
    assert "--enable-llm" in command


def test_worker_backend_runs_real_jsonl_contract(small_dxf, tmp_path):
    messages = []
    result = WorkerBackend().run(
        PluginConversionRequest(
            input_path=small_dxf,
            output_dir=str(tmp_path / "delivery"),
            output_format="geojson",
            python_executable=sys.executable,
            engine_root=str(PROJECT_ROOT),
        ),
        on_progress=messages.append,
    )
    assert result["total_primitives"] >= 1
    assert result["output_files"]
    assert result["report_html"]
    assert messages


def test_offline_demo_is_valid_and_runs_real_pipeline(tmp_path):
    demo = ensure_demo_dxf(tmp_path)
    assert demo.read_text(encoding="ascii").endswith("0\nEOF\n")
    result = WorkerBackend().run(
        PluginConversionRequest(
            input_path=str(demo),
            output_dir=str(tmp_path / "delivery"),
            output_format="gpkg",
            python_executable=sys.executable,
            engine_root=str(PROJECT_ROOT),
        )
    )
    assert result["total_primitives"] >= 8
    assert any(name.lower().endswith(".gpkg") for name in result["output_files"])


def test_quality_panel_never_uses_operational_scores_as_accuracy():
    snapshot = build_quality_snapshot({
        "health": {"score": 0.874},
        "stats": {"effective_auto_rate": 0.5},
    })
    assert snapshot.structural_health == "87.4%"
    assert snapshot.automatic_mapping == "50.0%"
    assert snapshot.verified_accuracy == "待评测"


def test_quality_panel_exposes_unseen_drawing_and_quarantined_guesses():
    snapshot = build_quality_snapshot({"stats": {
        "drawing_profile": "generic",
        "semantic_evidence_gate": {"geometry_only_quarantined": 45},
    }})
    assert snapshot.verified_accuracy == "待评测"
    assert "45" in snapshot.accuracy_note
    assert "跨项目" in snapshot.accuracy_note


def test_quality_panel_accepts_only_evidenced_verified_accuracy():
    snapshot = build_quality_snapshot({
        "quality_evaluation": {
            "status": "verified",
            "accuracy": 0.92,
            "sample_size": 250,
            "ground_truth_version": "gt-v1",
        }
    })
    assert snapshot.verified_accuracy == "92.0%"
    assert snapshot.accuracy_note == "人工 GT gt-v1 · n=250"


def test_worker_python_does_not_reuse_qgis_gui_executable(tmp_path):
    qgis = tmp_path / "qgis-ltr-bin.exe"
    python = tmp_path / "python.exe"
    qgis.touch()
    python.touch()
    assert default_worker_python(str(qgis), {}) == str(python.resolve())

from shapely.geometry import LineString

from cad2gis import __main__ as cli
from cad2gis.config import AppConfig
from cad2gis.context import PipelineContext
from cad2gis.fusion_audit import run_relation_audit, snapshot_business_state
from cad2gis.pipeline import Pipeline
from fusion_test_helpers import feature


def test_fusion_audit_default_is_disabled(app_config):
    assert (app_config.get("fusion_audit", {}) or {}).get("enabled") is False


def test_run_relation_audit_records_stats_without_mutating_features():
    ctx = PipelineContext()
    ctx.gis_features = [
        feature("CABLE", "C1", LineString([(0, 0), (1, 0)]))
    ]
    before = snapshot_business_state(ctx.gis_features)

    stats = run_relation_audit(ctx, tolerance=1e-8)

    assert ctx.stats["fusion_audit"]["relations"] == stats
    assert snapshot_business_state(ctx.gis_features) == before


def test_pipeline_stage_is_a_hard_noop_when_disabled():
    config = AppConfig().load()
    pipeline = Pipeline(config)
    ctx = PipelineContext()
    ctx.gis_features = [
        feature("CABLE", "C1", LineString([(0, 0), (1, 0)]))
    ]

    pipeline._stage5d_fusion_relation_audit(ctx)

    assert "fusion_audit" not in ctx.stats


def test_cli_fusion_audit_flag_reaches_pipeline_config(monkeypatch, tmp_path):
    source = tmp_path / "input.dxf"
    source.write_text("0\nEOF\n", encoding="ascii")
    captured = {}

    def fake_run(input_path, output_path, config, **kwargs):
        captured["input_path"] = input_path
        captured["config"] = config
        return PipelineContext()

    monkeypatch.setattr(cli, "run", fake_run)

    exit_code = cli.main(["--input", str(source), "--fusion-audit"])

    assert exit_code == 0
    assert captured["input_path"] == str(source)
    assert captured["config"].get("fusion_audit")["enabled"] is True

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from cad2gis.application import ConversionRequest, convert
from cad2gis.context import PipelineContext
from cad2gis.exceptions import ConfigError, OutputError, ParseError


@dataclass
class _Health:
    score: float


class _Context(PipelineContext):
    def __init__(self, output_path: Path):
        super().__init__(input_path="synthetic.dxf", output_path=str(output_path))
        self.output_path = str(output_path)
        self.output_format = "gpkg"
        self.health_report = _Health(0.91)
        self.stats = {
            "report_html": str(output_path.parent / "audit.html"),
            "report_json": str(output_path.parent / "audit.json"),
        }

    def summary(self):
        return {
            "total_primitives": 4,
            "total_gis_features": 3,
            "stats": dict(self.stats),
        }


def test_application_runs_shared_pipeline_and_returns_json_safe_result(
    tmp_path, monkeypatch
):
    input_path = tmp_path / "sample.dxf"
    input_path.write_text("0\nEOF\n", encoding="ascii")
    output_dir = tmp_path / "delivery"
    captured = {}

    def fake_run(input_value, output_value, config, **kwargs):
        captured.update({
            "input": input_value,
            "output": output_value,
            "source_epsg": config._raw.get("source_epsg"),
            "target_epsg": config._raw.get("target_epsg"),
            **kwargs,
        })
        gpkg = Path(output_value) / "gpkg" / "sample.gpkg"
        gpkg.parent.mkdir(parents=True)
        gpkg.write_bytes(b"SQLite format 3\x00")
        (Path(output_value) / "audit.html").write_text("ok", encoding="utf-8")
        (Path(output_value) / "audit.json").write_text("{}", encoding="utf-8")
        return _Context(gpkg)

    monkeypatch.setattr("cad2gis.pipeline.run", fake_run)
    result = convert(ConversionRequest(
        input_path=str(input_path),
        output_dir=str(output_dir),
        source_epsg=26192,
        target_epsg=4326,
    ))
    payload = result.to_dict()

    assert captured["source_epsg"] == 26192
    assert captured["target_epsg"] == 4326
    assert captured["output_format"] == "gpkg"
    assert payload["health"] == {"score": 0.91}
    assert payload["output_files"] == [
        "audit.html", "audit.json", "conversion_manifest.json", "gpkg/sample.gpkg",
        "workflow.html", "workflow.json",
    ]
    assert payload["contract_version"] == "1.0"
    assert payload["publication_status"] == "STAGING"
    import json
    manifest = json.loads((output_dir / payload["conversion_manifest"]).read_text())
    assert manifest["artifacts"]["file_003"] == "gpkg/sample.gpkg"
    workflow = json.loads((output_dir / manifest['workflow']['path']).read_text(encoding='utf8'))
    assert workflow['stages'][0]['status'] == 'MISSING'
    assert manifest['artifacts']['workflow'] == 'workflow.html'
    assert "conversion_manifest.json" not in manifest["artifacts"].values()
    assert payload["total_gis_features"] == 3


def test_application_rejects_missing_input(tmp_path):
    with pytest.raises(ParseError, match="不存在"):
        convert(ConversionRequest(
            input_path=str(tmp_path / "missing.dxf"),
            output_dir=str(tmp_path / "out"),
        ))


@pytest.mark.parametrize("available, installed, expected", [
    (False, False, False), (True, False, False), (True, True, True),
])
def test_optional_model_availability_never_blocks_rule_pipeline(
    tmp_path, monkeypatch, available, installed, expected
):
    from cad2gis.pipeline import Pipeline
    source = tmp_path / "sample.dxf"
    source.write_text("0\nEOF\n", encoding="ascii")
    monkeypatch.setattr("cad2gis.local_models.model_status", lambda *_: {
        "available": available, "error": "connection refused",
        "models": [{"id": "qwen3:1.7b", "installed": installed, "digest": "fixture"}],
    })
    called = []
    messages = []
    def fake_run(input_value, output_value, config, **kwargs):
        called.append(kwargs["enable_llm"])
        context = _Context(Path(output_value) / "sample.gpkg")
        if not expected:
            Pipeline(config, enable_llm=False)._stage3d_llm_candidates(context)
        else:
            assert config.get("llm_model_digest") == "fixture"
        return context
    monkeypatch.setattr("cad2gis.pipeline.run", fake_run)
    result = convert(ConversionRequest(str(source), str(tmp_path / "out"), enable_llm=True), messages.append)
    assert called == [expected]  # never retry the entire conversion
    if not expected:
        audit = result.to_dict()["stats"]["llm_context"]
        assert audit["requested"] and not audit["enabled"]
        assert audit["status"] == "rules_fallback"
        assert audit["signature_requests"] == 0
        assert "既有规则" in messages[0]
    else:
        assert not messages


def test_application_rejects_unknown_format(tmp_path):
    input_path = tmp_path / "sample.dxf"
    input_path.write_text("0\nEOF\n", encoding="ascii")
    with pytest.raises(OutputError, match="输出格式"):
        convert(ConversionRequest(
            input_path=str(input_path),
            output_dir=str(tmp_path / "out"),
            output_format="csv",
        ))


def test_application_rejects_missing_semantic_profile(tmp_path):
    input_path = tmp_path / "sample.dxf"
    input_path.write_text("0\nEOF\n", encoding="ascii")
    with pytest.raises(ConfigError, match="profile"):
        convert(ConversionRequest(
            input_path=str(input_path),
            output_dir=str(tmp_path / "out"),
            semantic_profile=str(tmp_path / "missing.yaml"),
        ))

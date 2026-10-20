import json
import subprocess
import sys
from pathlib import Path
from uuid import UUID

import pytest
from cad2gis.commands import RealCommandProvider
from cad2gis.commands.real import ReadSnapshot
from cad2gis.commands.v1_2 import CommandRequestV1_2

ROOT = Path(__file__).parents[2]


def snapshot():
    from cad2gis.scene.models import (
        ContextFeature,
        EngineeringPackage,
        Geometry,
        SceneManifest,
        SourceIdentity,
        SourceRecord,
        VersionSet,
    )

    source = SourceRecord(
        source_uuid=UUID(int=83),
        identity=SourceIdentity(
            provider="SYNTHETIC_TEST", dataset_id="scene-golden", native_id="source-83"
        ),
        sha256="a" * 64,
        license="NOT_RECORDED",
        captured_at="NOT_RECORDED",
    )
    return ReadSnapshot(
        package=EngineeringPackage(
            manifest=SceneManifest(
                project_uuid=UUID(int=81),
                scene_uuid=UUID(int=82),
                versions=VersionSet(
                    ruleset="test-context-v1",
                    producer="SyntheticSceneFixture",
                    source_profile="synthetic",
                ),
                sample_kind="SYNTHETIC_TEST",
                project_crs="EPSG:3857",
                crs_confirmed=True,
                sources=[source],
                scope="CONTEXT_ONLY",
                input_role="PUBLIC_CONTEXT",
                missing_items=["ENGINEERING_WORKSPACE_NOT_CREATED"],
            ),
            context=[
                ContextFeature(
                    fw_uuid=UUID(int=84),
                    source_uuid=source.source_uuid,
                    native_id="road-1",
                    role="roads",
                    stage="RAW",
                    geometry=Geometry(type="LineString", coordinates=[[0, 0], [1, 0]]),
                    crs="EPSG:3857",
                    properties={"name": "Synthetic road", "vendor": "UNKNOWN_VALUE"},
                )
            ],
        ),
        design_missing_items=["ENGINEERING_WORKSPACE_NOT_CREATED"],
    )


def generate_results():
    provider = RealCommandProvider(
        snapshot,
        allowed_channel="SCRIPT",
        actor_id="fixture-designer",
        contract_version="1.2",
    )
    rows = []
    for index, (command, params) in enumerate(
        [
            ("scene.inspect", {}),
            ("context.inspect", {"role": "roads", "limit": 1}),
            ("context.inspect", {"stage": "NORMALIZED"}),
            ("context.details", {"feature_uuid": str(UUID(int=84))}),
            ("context.details", {"feature_uuid": str(UUID(int=999))}),
            ("context.inspect", {"role": "IMB"}),
        ]
    ):
        result = provider.request(
            CommandRequestV1_2(
                request_id=UUID(int=91 + index),
                command_id=command,
                actor_id="fixture-designer",
                channel="SCRIPT",
                context=provider.context(),
                parameters=params,
            )
        )
        rows.append({"parameters": params, "result": result.to_record()})
    return {
        "contract_version": "1.2",
        "sample_kind": "SYNTHETIC_TEST",
        "examples": rows,
    }


def test_versioned_schema_assets_and_goldens_match_real_reads():
    try:
        from cad2gis.commands.assets_v1_2 import schema_assets
    except ImportError:
        pytest.fail("version1.2 portable schemas missing")
    for relative, expected in schema_assets().items():
        assert json.loads((ROOT / relative).read_text(encoding="utf-8")) == expected
    assert (
        json.loads(
            (ROOT / "cad2gis/commands/fixtures/v1_2/read_goldens.json").read_text(
                encoding="utf-8"
            )
        )
        == generate_results()
    )


def test_scene_contract_gate_does_not_load_gis_or_agent():
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/check_g1_scene_contracts.py")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "no GIS/QGIS/Agent" in result.stdout


def test_version_mismatch_is_refused_before_loading_source():
    calls = []
    provider = RealCommandProvider(
        lambda: calls.append(1),
        allowed_channel="SCRIPT",
        actor_id="fixture-designer",
        contract_version="1.2",
    )
    record = CommandRequestV1_2(
        request_id=UUID(int=999),
        command_id="scene.inspect",
        actor_id="fixture-designer",
        channel="SCRIPT",
        context=snapshot().context(),
    ).to_record()
    record["contract_version"] = "1.1"
    assert provider.request(record).error.code == "INVALID_REQUEST"
    assert not calls

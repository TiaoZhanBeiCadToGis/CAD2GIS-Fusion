import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from cad2gis.application import ConversionRequest, convert
from cad2gis.mcp.contracts import ToolError
from cad2gis.mcp.storage import McpSettings


def operations():
    from cad2gis.mcp.operations import prepare_request, run_operation
    return prepare_request, run_operation


def test_inspection_writes_to_explicit_cache_and_preserves_source(small_dxf, tmp_path):
    prepare, run = operations()
    before = Path(small_dxf).read_bytes()
    request = prepare(McpSettings((tmp_path,), tmp_path / 'state'), 'INSPECT', {'input_path': small_dxf})
    result = run('INSPECT', request, tmp_path / 'inspect', lambda _: None)
    assert result['inspection']['source_sha256'] == hashlib.sha256(before).hexdigest()
    assert (tmp_path / 'state/intake-cache').is_dir()
    assert (tmp_path / 'inspect/inspection.json').is_file()
    assert Path(small_dxf).read_bytes() == before


def test_conversion_matches_shared_core_manifest(small_dxf, tmp_path):
    prepare, run = operations()
    arguments = dict(input_path=small_dxf, source_epsg=4547, target_epsg=4326)
    request = prepare(McpSettings((tmp_path,), tmp_path / 'state'), 'CONVERT', arguments)
    result = run('CONVERT', request, tmp_path / 'mcp', lambda _: None)
    convert(ConversionRequest(input_path=small_dxf, output_dir=str(tmp_path / 'direct'),
                              source_epsg=4547, target_epsg=4326))
    wrapped = json.loads((tmp_path / 'mcp/conversion_manifest.json').read_text(encoding='utf-8'))
    direct = json.loads((tmp_path / 'direct/conversion_manifest.json').read_text(encoding='utf-8'))
    for name in ('crs', 'layer_counts', 'quality_gate', 'publication_status'):
        assert wrapped[name] == direct[name]
        assert result['summary'][name] == direct[name]
    assert wrapped['converter']['profile_resolution'] == direct['converter']['profile_resolution']
    assert result['qgis_build']['status'] == 'NOT_REQUESTED'


def test_changed_source_cannot_reuse_inspection_or_conversion(small_dxf, tmp_path):
    prepare, run = operations()
    request = prepare(McpSettings((tmp_path,), tmp_path / 'state'), 'CONVERT', {'input_path': small_dxf})
    Path(small_dxf).write_bytes(Path(small_dxf).read_bytes() + b'\n')
    with pytest.raises(ToolError) as caught:
        run('CONVERT', request, tmp_path / 'output', lambda _: None)
    assert caught.value.code == 'SOURCE_CHANGED'


def test_change_during_conversion_is_detected(small_dxf, tmp_path):
    prepare, run = operations()
    request = prepare(McpSettings((tmp_path,), tmp_path / 'state'), 'CONVERT', {'input_path': small_dxf})
    changed = []

    def progress(_):
        if not changed:
            Path(small_dxf).write_bytes(Path(small_dxf).read_bytes() + b'\n')
            changed.append(True)

    with pytest.raises(ToolError) as caught:
        run('CONVERT', request, tmp_path / 'output', progress)
    assert caught.value.code == 'SOURCE_CHANGED'


def test_dwg_without_converter_and_unknown_profile_are_actionable(tmp_path, monkeypatch):
    prepare, _ = operations()
    from cad2gis import dwg_converter
    for name in ('find_accoreconsole', 'find_oda', 'find_libredwg'):
        monkeypatch.setattr(dwg_converter, name, lambda: None)
    drawing = tmp_path / 'drawing.dwg'
    drawing.write_bytes(b'AC1032')
    settings = McpSettings((tmp_path,), tmp_path / 'state')
    with pytest.raises(ToolError) as caught:
        prepare(settings, 'CONVERT', {'input_path': str(drawing)})
    assert caught.value.code == 'RUNTIME_NOT_AVAILABLE'
    source = tmp_path / 'drawing.dxf'
    source.write_text('0\nEOF\n')
    with pytest.raises(ToolError) as caught:
        prepare(settings, 'CONVERT', {'input_path': str(source), 'profile_id': 'invented'})
    assert caught.value.code == 'PROFILE_UNKNOWN'


def test_qgis_failure_retains_unvalidated_gis(small_dxf, tmp_path, monkeypatch):
    prepare, run = operations()
    from cad2gis.mcp import delivery
    monkeypatch.setattr(delivery, 'find_qgis_python', lambda: Path(sys.executable))
    monkeypatch.setattr(delivery.subprocess, 'run', lambda *a, **k:
                        subprocess.CompletedProcess(a, 2, stdout='controlled failure', stderr=''))
    request = prepare(McpSettings((tmp_path,), tmp_path / 'state'), 'CONVERT',
                      dict(input_path=small_dxf, delivery='qgis_project'))
    with pytest.raises(ToolError) as caught:
        run('CONVERT', request, tmp_path / 'partial', lambda _: None)
    assert caught.value.code == 'QGIS_BUILD_FAILED'
    manifest = json.loads((tmp_path / 'partial/conversion_manifest.json').read_text(encoding='utf-8'))
    assert manifest['publication_status'] == 'STAGING'
    assert list((tmp_path / 'partial/gpkg').glob('*.gpkg'))


def test_actual_qgis_package_contains_eight_valid_layer_families(small_dxf, tmp_path):
    prepare, run = operations()
    from cad2gis.runtime_paths import find_qgis_python
    try:
        find_qgis_python()
    except FileNotFoundError:
        pytest.skip('QGIS host unavailable')
    request = prepare(McpSettings((tmp_path,), tmp_path / 'state'), 'CONVERT',
                      dict(input_path=small_dxf, source_epsg=4547, delivery='qgis_project'))
    result = run('CONVERT', request, tmp_path / 'delivery', lambda _: None)
    assert result['qgis_build']['status'] == 'COMPLETED'
    assert result['summary']['publication_status'] == 'VALIDATED'
    shape = tmp_path / 'delivery/Shape'
    assert len(list(shape.glob('*.qml'))) == len(list(shape.glob('*.qmd'))) == 8
    assert len(list(shape.glob('*.qgz'))) == 1


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows batch argument regression')
def test_qgis_metacharacter_filename_is_data_not_shell(small_dxf, tmp_path):
    prepare, run = operations()
    from cad2gis.runtime_paths import find_qgis_python
    try:
        find_qgis_python()
    except FileNotFoundError:
        pytest.skip('QGIS host unavailable')
    # Harmless command is deliberately embedded to detect batch interpretation.
    source = tmp_path / 'safe&ver&rem.dxf'
    source.write_bytes(Path(small_dxf).read_bytes())
    request = prepare(McpSettings((tmp_path,), tmp_path / 'state'), 'CONVERT',
                      dict(input_path=str(source), source_epsg=4547, delivery='qgis_project'))
    result = run('CONVERT', request, tmp_path / 'delivery', lambda _: None)
    assert result['qgis_build']['status'] == 'COMPLETED'
    assert (tmp_path / 'delivery/gpkg/safe&ver&rem.gpkg').is_file()

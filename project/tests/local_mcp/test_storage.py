from pathlib import Path

import pytest
from pydantic import ValidationError


def test_mutation_after_verification_cannot_return_old_digest_with_new_text(tmp_path, monkeypatch):
    from cad2gis.mcp import storage
    from cad2gis.mcp.contracts import ToolError
    path = tmp_path / 'report.txt'
    path.write_text('old', encoding='utf-8')
    record = storage.register_artifacts(tmp_path)[0]
    original = storage.verified_artifact
    changed = []

    def change_after_verification(root, artifact):
        result = original(root, artifact)
        if not changed:
            path.write_text('new', encoding='utf-8')
            changed.append(True)
        return result

    monkeypatch.setattr(storage, 'verified_artifact', change_after_verification)
    with pytest.raises(ToolError) as caught:
        storage.read_artifact(tmp_path, record)
    assert caught.value.code == 'ARTIFACT_CHANGED'


def components():
    from cad2gis.mcp.contracts import ConvertArguments, ToolError
    from cad2gis.mcp.storage import (
        McpSettings, read_artifact, register_artifacts, resolve_input,
    )
    return McpSettings, ToolError, ConvertArguments, resolve_input, register_artifacts, read_artifact


def test_resolves_chinese_input_and_rejects_outside_root(tmp_path):
    Settings, Error, _, resolve, _, _ = components()
    root = tmp_path / '图纸 with spaces'
    root.mkdir()
    source = root / '源图.dxf'
    source.write_text('0\nEOF\n')
    settings = Settings((root,), tmp_path / 'state')
    assert resolve(settings, str(source)) == source.resolve()
    outsider = tmp_path / 'outside.dxf'
    outsider.write_text('0\nEOF\n')
    with pytest.raises(Error) as caught:
        resolve(settings, str(outsider))
    assert caught.value.code == 'INPUT_OUTSIDE_ROOT'


@pytest.mark.parametrize(('name', 'exists', 'code'), [
    ('missing.dxf', False, 'INPUT_NOT_FOUND'),
    ('bad.exe', True, 'INPUT_FORMAT_UNSUPPORTED'),
])
def test_rejects_unusable_input(tmp_path, name, exists, code):
    Settings, Error, _, resolve, _, _ = components()
    path = tmp_path / name
    if exists:
        path.write_text('not a drawing')
    with pytest.raises(Error) as caught:
        resolve(Settings((tmp_path,), tmp_path / 'state'), str(path))
    assert caught.value.code == code


def test_tool_request_does_not_accept_shell_options_or_coerced_epsg():
    _, _, Request, _, _, _ = components()
    for fields in ({'shell': 'anything'}, {'source_epsg': True}, {'source_epsg': '4326'},
                   {'output_format': 'exe'}, {'delivery': 'qgis_project', 'output_format': 'geojson'}):
        with pytest.raises(ValidationError):
            Request(input_path='drawing.dxf', **fields)


def test_registered_artifact_detects_changes(tmp_path):
    _, Error, _, _, register, read = components()
    report = tmp_path / 'report.json'
    report.write_text('{"ok":true}', encoding='utf-8')
    record = register(tmp_path)[0]
    assert read(tmp_path, record)['text'] == '{"ok":true}'
    report.write_text('{"ok":false}', encoding='utf-8')
    with pytest.raises(Error) as caught:
        read(tmp_path, record)
    assert caught.value.code == 'ARTIFACT_CHANGED'


def test_chinese_text_pages_reconstruct_without_cutting_codepoints(tmp_path):
    _, _, _, _, register, read = components()
    text = '中文图纸🙂 — engineering evidence\n' * 3
    (tmp_path / 'report.txt').write_text(text, encoding='utf-8', newline='')
    record = register(tmp_path)[0]
    offset, chunks = 0, []
    while True:
        page = read(tmp_path, record, offset=offset, limit=7)
        chunks.append(page['text'])
        assert len(page['text'].encode('utf-8')) <= 7
        if not page['has_more']:
            break
        assert page['next_offset'] > offset
        offset = page['next_offset']
    assert ''.join(chunks) == text


def test_binary_returns_metadata_and_bounded_text_limits(tmp_path):
    _, Error, _, _, register, read = components()
    binary = tmp_path / 'network.gpkg'
    binary.write_bytes(b'SQLite format 3\x00\xff')
    record = register(tmp_path)[0]
    result = read(tmp_path, record)
    assert result['local_path'] == str(binary.resolve())
    assert result['text'] is None
    assert result['mime_type'] == 'application/geopackage+sqlite3'
    with pytest.raises(Error):
        read(tmp_path, record, limit=65537)


def test_does_not_register_escaping_links(tmp_path):
    _, Error, _, _, register, _ = components()
    out = tmp_path / 'output'
    out.mkdir()
    secret = tmp_path / 'outside.txt'
    secret.write_text('outside')
    try:
        (out / 'link.txt').symlink_to(secret)
    except OSError:
        pytest.skip('OS does not grant symlink creation')
    with pytest.raises(Error):
        register(out)

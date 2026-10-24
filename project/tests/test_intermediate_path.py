"""Installed QGIS profiles can push the immutable DXF cache beyond MAX_PATH."""
import os
from pathlib import Path

import pytest

from cad2gis.config import AppConfig
from cad2gis.pipeline import Pipeline
from cad2gis.source_replay import file_hash, load_bundle


@pytest.mark.skipif(os.name != 'nt', reason='Windows QGIS path regression')
def test_long_profile_cache_survives_copy_hash_and_evidence_bundle(tmp_path, small_dxf, monkeypatch):
    monkeypatch.chdir(tmp_path)
    config = AppConfig().load()
    config._raw['source_epsg'] = 3857
    config._raw['target_epsg'] = 3857
    config._raw['intermediate_dir'] = str(Path('profile-' + 'a' * 90) / ('plugins-' + 'b' * 70) / 'engine/data/temp')
    result = Pipeline(config, enable_llm=False).run(small_dxf, str(tmp_path / 'delivery'))
    cached = result.stats['source_evidence_dxf']
    assert len(cached) > 260
    assert Path(cached).is_file()
    assert file_hash(cached) == result.stats['parsed_dxf_sha256']
    artifact_root = Path(result.stats['conversion_manifest']).parent
    index = load_bundle(artifact_root / 'audit/source_evidence', file_hash(small_dxf))
    assert index['dxf_sha256'] == result.stats['parsed_dxf_sha256']

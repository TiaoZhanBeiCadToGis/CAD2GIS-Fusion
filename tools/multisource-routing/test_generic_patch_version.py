from pathlib import Path
import pytest
import install_generic_patch as api


def setup(tmp_path,monkeypatch):
    plugin=tmp_path/'plugin';plugin.mkdir()
    metadata=b'[general]\r\nname=FiberWeave\r\nversion=1.5.12\r\ndescription=Existing description\r\n'
    (plugin/'metadata.txt').write_bytes(metadata)
    source=tmp_path/'source.py';source.write_text('value = 1\n','utf8')
    monkeypatch.setattr(api,'mappings',lambda:{'engine/example.py':source})
    presets=plugin/'surveys/multisource/example.json';presets.parent.mkdir(parents=True);presets.write_text('{}','utf8')
    return plugin,metadata


def test_explicit_patch_version_changes_only_version_and_preserves_presets(tmp_path,monkeypatch):
    plugin,before=setup(tmp_path,monkeypatch)
    result=api.install(plugin,tmp_path/'out',version='1.5.13')
    assert (plugin/'metadata.txt').read_bytes()==before.replace(b'version=1.5.12',b'version=1.5.13')
    assert result['plugin_version']=='1.5.13'
    assert result['metadata_other_bytes_unchanged']is True
    assert result['protected_preset_json_count']==1
    assert result['protected_files_unchanged']is True


@pytest.mark.parametrize('version',['1.5.13\nname=oops','bad'])
def test_invalid_version_does_not_mutate_the_installation(tmp_path,monkeypatch,version):
    plugin,before=setup(tmp_path,monkeypatch)
    with pytest.raises(ValueError,match='VERSION'):
        api.install(plugin,tmp_path/'out',version=version)
    assert (plugin/'metadata.txt').read_bytes()==before
    assert not(plugin/'engine/example.py').exists()

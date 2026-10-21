from cad2gis.mcp.outputs import RESPONSES
from cad2gis.mcp.service import LocalToolchain
from cad2gis.mcp.storage import McpSettings


def test_shared_registry_is_queryable_without_accepting_or_persisting_facts(tmp_path):
    with LocalToolchain(McpSettings((tmp_path,), tmp_path / 'state')) as service:
        result = service.call('cad2gis_match_terms', dict(
            terms=['PBO', '24 FO', 'unknown box', 'ＦＤＴ'],
            source_field='text_content'))
        RESPONSES['cad2gis_match_terms'].model_validate(result)
        assert result['ok'], result
        data = result['data']
        assert data['status'] == 'REVIEW_REQUIRED'
        assert data['source_verified'] is data['formal_output_modified'] is False
        assert data['items'][0]['candidates']
        assert data['items'][1]['candidates']
        assert data['items'][2]['candidates'] == []
        assert data['items'][3]['raw_value'] == 'ＦＤＴ'
        assert data['items'][3]['candidates']
        assert not service.jobs.states


def test_registry_lookup_rejects_write_authority_and_unbounded_input(tmp_path):
    with LocalToolchain(McpSettings((tmp_path,), tmp_path / 'state')) as service:
        for arguments in (
            dict(terms=['PBO'], accepted=True),
            dict(terms=['PBO'] * 33),
            dict(terms=['PBO'], source_field='shell'),
            dict(terms=['a'] * 2, actor_id='admin'),
        ):
            result = service.call('cad2gis_match_terms', arguments)
            assert not result['ok']
            assert result['error']['code'] == 'INVALID_ARGUMENTS'


def test_invalid_registry_returns_typed_failure(tmp_path, monkeypatch):
    from cad2gis.exceptions import ConfigError
    from cad2gis.mcp import semantics

    def invalid(_):
        raise ConfigError('malformed registry')

    monkeypatch.setattr(semantics.AppConfig, 'load', invalid)
    with LocalToolchain(McpSettings((tmp_path,), tmp_path / 'state')) as service:
        result = service.call('cad2gis_match_terms', dict(terms=['PBO']))
        assert result['error']['code'] == 'CONFIGURATION_INVALID'

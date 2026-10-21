import json

import pytest
import yaml

from scripts.configure_mcp_clients import cursor_content, deepseek_content, install


def test_cursor_keeps_existing_servers_and_preferences():
    before = json.dumps(dict(mcpServers=dict(existing=dict(command='keep')),
                             unrelated=True))
    after = json.loads(cursor_content(before, dict(command='fiberweave')))
    assert after['mcpServers']['existing']['command'] == 'keep'
    assert after['mcpServers']['fiberweave']['command'] == 'fiberweave'
    assert after['unrelated'] is True


def test_deepseek_insert_is_idempotent_and_keeps_user_settings():
    before = '# user comment\n- id: ui-theme\n  config:\n    fontSize: 17\n'
    config = dict(command='python', args=['-m', 'services.mcp_server'], env={})
    after = deepseek_content(before, config)
    assert after.startswith(before)
    assert deepseek_content(after, config) == after
    data = yaml.safe_load(after)
    assert data[0]['config']['fontSize'] == 17
    assert data[1]['insert'][0]['config']['serverName'] == 'fiberweave'


def test_deepseek_accepts_empty_flow_sequence_and_preserves_comments():
    after = deepseek_content('# fresh profile\n[] # keep this\n', dict(command='python'))
    assert '# fresh profile' in after and '# keep this' in after
    assert len(yaml.safe_load(after)) == 1
    assert deepseek_content(after, dict(command='python')) == after


@pytest.mark.parametrize('before', ['[{id: existing}]\n', '- id: existing\n...\n'])
def test_deepseek_refuses_unsupported_yaml_without_changing_file(tmp_path, before):
    path = tmp_path / 'cordis.patch.yml'
    path.write_text(before, encoding='utf-8')
    with pytest.raises(ValueError, match='Cannot append'):
        install(path, lambda text: deepseek_content(text, dict(command='python')),
                tmp_path / 'backup')
    assert path.read_text(encoding='utf-8') == before
    assert not (tmp_path / 'backup').exists()


def test_deepseek_keeps_custom_tags_without_evaluating_them():
    before = '- id: existing\n  config: !custom "${notEvaluated}"\n'
    after = deepseek_content(before, dict(command='python'))
    assert after.startswith(before)
    assert isinstance(yaml.compose(after), yaml.SequenceNode)

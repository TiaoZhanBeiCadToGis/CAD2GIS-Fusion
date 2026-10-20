from uuid import uuid4

import pytest

from cad2gis.commands import CommandRequest, MockProvider
from cad2gis.scene.models import fingerprint


def session_type():
    # A missing implementation is an explicit red assertion, not an import crash.
    import importlib.util
    assert importlib.util.find_spec('qgis_plugin.cad2gis_design.workbench') is not None, 'Q1 session is not implemented'
    from qgis_plugin.cad2gis_design.workbench.session import ReadOnlySession
    return ReadOnlySession


def session(fixture='topology_gap'):
    result = session_type()(MockProvider(fixture))
    result.refresh()
    return result


def test_select_issue_object_inspect_then_clear_without_changing_provider():
    current = session()
    before = fingerprint(current.provider.package())
    issue = current.issues[0]
    current.select(issue['object_uuids'])
    assert [o['code'] for o in current.selected] == ['PREMISE']
    assert current.context_record()['selection'][0]['fw_uuid'] == issue['object_uuids'][0]
    current.clear()
    assert current.selected == []
    assert current.context_record()['selection'] == []
    assert fingerprint(current.provider.package()) == before


def test_agent_and_qgis_read_same_selection_and_accept_location_once():
    current = session()
    current.select(current.issues[0]['object_uuids'])
    snap = current.snapshot()
    agent = MockProvider('topology_gap', allowed_channel='AGENT')
    result = agent.request(CommandRequest(request_id=uuid4(), command_id='selection.inspect',
        actor_id='trusted-agent-adapter', channel='AGENT', context=snap['context'],
        parameters={'offset': 0, 'limit': 100}))
    assert result.data['items'] == current.selected
    refs = [o['fw_uuid'] for o in result.data['items']]
    assert current.locate(snap, refs) is True
    assert current.locate(snap, refs) is False


@pytest.mark.parametrize('change', ['clear', 'refresh', 'invalidate', 'selection'])
def test_late_location_does_not_restore_stale_selection(change):
    current = session()
    snap = current.snapshot()
    refs = current.issues[0]['object_uuids']
    if change == 'selection':
        current.select([current.objects[0]['fw_uuid']])
    else:
        getattr(current, change)()
    selected = list(current.selected)
    assert current.locate(snap, refs) is False
    assert current.selected == selected


def test_wrong_project_and_unknown_uuid_do_not_replace_selection():
    current = session()
    current.select([current.objects[0]['fw_uuid']])
    snap = current.snapshot()
    snap['context']['project_uuid'] = str(uuid4())
    assert current.locate(snap, current.issues[0]['object_uuids']) is False
    with pytest.raises(ValueError, match='未知对象'):
        current.select([str(uuid4())])
    assert current.selected[0]['code'] == 'SITE'


def test_crs_blocked_still_allows_attribute_inspection():
    current = session('crs_blocked')
    assert current.readiness['ready'] is False
    assert current.context_record()['project_crs'] is None
    current.select([current.objects[0]['fw_uuid']])
    assert current.selected[0]['code'] == 'SITE'


def test_reads_multiple_pages_and_rejects_changed_provider_context():
    current = session_type()(MockProvider(), page_size=2)
    current.refresh()
    assert len(current.objects) == 15
    # A replacement provider is a production integration boundary, not a fake
    # algorithm. A different frozen package must invalidate the old view.
    current.provider = MockProvider('crs_blocked')
    with pytest.raises(ValueError, match='上下文'):
        current.select([current.objects[0]['fw_uuid']])
    assert current.selected == []
    assert current.objects == []

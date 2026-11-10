import importlib.util
from pathlib import Path
import pytest


def backend():
    p=Path(__file__).with_name('entry_quota.py')
    assert p.exists(), 'central entry quota reader missing'
    spec=importlib.util.spec_from_file_location('entry_quota_tested',p);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m


def test_new_plan_default_three_and_legacy_explicit_two_are_distinct():
    m=backend()
    assert m.maximum_shared_entries({})==3
    for context in [dict(maximum_shared_boundary_entries_per_group=2),dict(geometry=dict(maximum_shared_boundary_entries_per_group=2)),dict(config=dict(maximum_shared_boundary_entries_per_group=2)),dict(routing_policy=dict(maximum_shared_boundary_entries_per_group=2))]:
        assert m.maximum_shared_entries(context)==2
    assert m.maximum_shared_entries(dict(geometry=dict(maximum_shared_boundary_entries_per_group=3)))==3
    assert m.maximum_shared_entries({'maximum_shared_boundary_entries_per_group':3},{'routing_policy':{'maximum_shared_boundary_entries_per_group':2}})==2
    assert m.portfolio_variant(3)=='THREE' and m.portfolio_variant(2)=='TWO'


@pytest.mark.parametrize('value',[True,0,-1,2.5,'3',None])
def test_invalid_explicit_entry_quota_never_falls_back_or_loosens(value):
    with pytest.raises(ValueError,match='SHARED_ENTRY_QUOTA_POLICY'):
        backend().maximum_shared_entries({'routing_policy':{'maximum_shared_boundary_entries_per_group':value}})


def test_entry_count_deduplicates_physical_identity_and_exempts_internal_and_openings():
    m=backend();gates=[dict(id='a',group_id='G',physical_entry_id='same'),dict(id='b',group_id='G',physical_entry_id='same'),dict(id='internal',group_id='G',quota_role='INTERNAL_SHARED_BOUNDARY'),dict(id='opening',group_id='G',quota_role='VISIBLE_PUBLIC_OPENING')]
    assert m.physical_entry_counts(gates,[g['id'] for g in gates])=={'G':1}
    assert m.entry_can_be_selected(gates[1],gates,['a'],1)
    assert m.entry_can_be_selected(gates[2],gates,['a'],1)
    assert not m.entry_can_be_selected(dict(id='fourth',group_id='G'),gates,['a'],1)


def test_snapshot_active_limit_honors_resolved_request_and_never_loosens_policy(monkeypatch):
    m=backend();monkeypatch.setenv('FIBERWEAVE_SHARED_ENTRY_LIMIT','3')
    assert m.active_shared_entries({'routing_policy':{'maximum_shared_boundary_entries_per_group':2}})==2
    monkeypatch.setenv('FIBERWEAVE_SHARED_ENTRY_LIMIT','2')
    assert m.active_shared_entries({'geometry':{'maximum_shared_boundary_entries_per_group':3}})==2

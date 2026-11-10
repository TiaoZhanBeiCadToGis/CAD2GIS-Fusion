"""Shared physical entrance limits, independent of geometry or solver costs."""
KEY = 'maximum_shared_boundary_entries_per_group'
EXEMPT_ROLES = {'INTERNAL_SHARED_BOUNDARY', 'VISIBLE_PUBLIC_OPENING'}


def maximum_shared_entries(*contexts, default=3):
    """Read actual request/contract/policy values; conflicting limits keep the tighter one.

    No absent value can widen an explicit old two-entry contract. Malformed
    explicit values fail instead of silently falling back to the new default.
    """
    values = []
    def collect(context):
        if not isinstance(context, dict):
            return
        if KEY in context:
            value = context[KEY]
            if type(value) is not int or value < 1:
                raise ValueError('SHARED_ENTRY_QUOTA_POLICY')
            values.append(value)
        for key in ('geometry', 'routing_policy', 'contract', 'config'):
            collect(context.get(key))
    for context in contexts:
        collect(context)
    if type(default) is not int or default < 1:
        raise ValueError('SHARED_ENTRY_QUOTA_POLICY')
    return min(values) if values else default


def portfolio_variant(maximum):
    maximum = maximum_shared_entries({KEY: maximum})
    return {1: 'ONE', 2: 'TWO', 3: 'THREE'}.get(maximum, 'CAP_' + str(maximum))


def active_shared_entries(*contexts, default=3):
    """Snapshot hook: a worker supplies its already resolved request cap."""
    import os
    value = os.environ.get('FIBERWEAVE_SHARED_ENTRY_LIMIT')
    if value is not None:
        if not value.isdigit():
            raise ValueError('SHARED_ENTRY_QUOTA_POLICY')
        contexts = (*contexts, {KEY: int(value)})
    return maximum_shared_entries(*contexts, default=default)


def counted_entry(gate):
    return gate.get('quota_role') not in EXEMPT_ROLES


def physical_entry_counts(gates, selected):
    selected = set(selected)
    groups = {}
    for gate in gates:
        if gate['id'] in selected and counted_entry(gate):
            groups.setdefault(gate['group_id'], set()).add(gate.get('physical_entry_id', gate['id']))
    return {group: len(entries) for group, entries in groups.items()}


def entry_can_be_selected(gate, gates, selected, maximum):
    if gate['id'] in selected:
        return False
    if not counted_entry(gate):
        return True
    physical = {g.get('physical_entry_id', g['id']) for g in gates
                if g['id'] in selected and g['group_id'] == gate['group_id'] and counted_entry(g)}
    return gate.get('physical_entry_id', gate['id']) in physical or len(physical) < maximum

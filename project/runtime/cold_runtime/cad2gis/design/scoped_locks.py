"""Preserve candidate protections in their original option scope."""
from collections.abc import Mapping

from cad2gis.design.engineering_workspace import EngineeringWorkspaceError
from cad2gis.scene.models import fingerprint


def project_scoped_locks(options, binding):
    entries = binding.get('scoped_native_locks', [])
    if not isinstance(entries, list):
        raise EngineeringWorkspaceError('REGENERATION_SCOPED_LOCK_INVALID')
    scenarios = {x.candidate_package.option_key: x.scenario for x in options}
    for entry in entries:
        if not isinstance(entry, Mapping) or set(entry) != {
            'option_key', 'candidate_id', 'object_uuid', 'stage_run_id', 'value_digest', 'lock',
        }:
            raise EngineeringWorkspaceError('REGENERATION_SCOPED_LOCK_INVALID')
        option, candidate, key, lock = entry['option_key'], entry['candidate_id'], entry['object_uuid'], entry['lock']
        identity = binding.get('identity_map', {}).get(key, {})
        if (
            not isinstance(lock, Mapping) or binding.get('locks', {}).get(key) != lock
            or identity.get('native_option') != option or identity.get('native_candidate_id') != candidate
            or identity.get('canonical_digest') != lock.get('value_digest')
            or lock.get('object_uuid') != key or option not in scenarios
            or not all(isinstance(lock.get(field), str) and lock[field].strip() for field in ('actor_id', 'reason'))
        ):
            raise EngineeringWorkspaceError('REGENERATION_SCOPED_LOCK_INVALID')
        scenario = scenarios[option]
        proposal = next((x for x in (*scenario.candidate_objects, *scenario.candidate_relations)
                         if x.candidate_id == candidate), None)
        if proposal is None or fingerprint(proposal.to_record()) != entry['value_digest']:
            raise EngineeringWorkspaceError('REGENERATION_PERSISTED_LOCK_CONFLICT')
        locks = scenario.metadata.setdefault('staged_manual_locks', {})
        old = locks.get(candidate)
        if lock.get('origin') == 'NATIVE_STAGE':
            if old != lock.get('native_lock'):
                raise EngineeringWorkspaceError('REGENERATION_PERSISTED_LOCK_CONFLICT')
            continue
        working = binding.get('effective_snapshot', {}).get('source_binding', {}).get('working_state', {})
        if working.get('locks', {}).get(key) != lock:
            raise EngineeringWorkspaceError('REGENERATION_SCOPED_LOCK_INVALID')
        if old is not None and old.get('actor') != lock['actor_id']:
            raise EngineeringWorkspaceError('REGENERATION_PERSISTED_LOCK_CONFLICT')
        projected = dict(old) if old is not None else {
            'actor': lock['actor_id'], 'reason': lock['reason'],
            'stage_run_id': entry['stage_run_id'], 'value_digest': entry['value_digest'],
        }
        if old is not None and 'working_lock_source' not in old:
            projected['native_origin_lock'] = dict(old)
        projected['working_lock_source'] = {
            'project_uuid': binding['project_uuid'], 'object_uuid': key,
            'lock': dict(lock), 'lock_digest': fingerprint(lock),
        }
        locks[candidate] = projected
    return options

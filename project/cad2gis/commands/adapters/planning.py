"""Negotiated research overrides and coordinated protection operations."""

from cad2gis.commands.models import Change
from cad2gis.commands.v1_10 import (
    PLANNING_PARAMETERS,
    CommandExecutionV1_10,
    CommandPreviewV1_10,
    CommandReceiptV1_10,
    CommandRequestV1_10,
    CommandResultV1_10,
    PlanningGenerationReadData,
)
from cad2gis.design.pbo_overrides import PboLocationOverride
from cad2gis.design.staged_generation import (
    generate_overridden_staged,
    with_stage_decisions,
)
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError

from .incremental import IncrementalProjectService
from .incremental_artifacts import (
    GENERATION_COMMANDS,
    check_source_pointer,
    source_pointer,
)
from .stage_unlock import active_record
from .stage_working import _target, review_decisions


class PlanningProjectService(IncrementalProjectService):
    request_type = CommandRequestV1_10
    execution_type = CommandExecutionV1_10
    preview_type = CommandPreviewV1_10
    receipt_type = CommandReceiptV1_10
    result_type = CommandResultV1_10
    supports_planning_controls = True
    review_commands = IncrementalProjectService.review_commands | set(PLANNING_PARAMETERS)
    write_commands = IncrementalProjectService.write_commands | set(PLANNING_PARAMETERS)
    read_commands = IncrementalProjectService.read_commands | {'review.read_lock_proofs'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        previous = self.context_bindings
        self.context_bindings = lambda: {
            **previous(), 'planning_controls': {'version': '1.10', 'location_scope': 'SHARED_PBO'},
        }

    def _params(self, req):
        if req.command_id in PLANNING_PARAMETERS:
            return PLANNING_PARAMETERS[req.command_id].model_validate(req.parameters).to_record()
        return super()._params(req)

    def _is_extension(self, command):
        return command in PLANNING_PARAMETERS or super()._is_extension(command)

    def _build_incremental_checkpoint(self, req, snapshot, source, request, previous, changed, decisions, params, now):
        overrides = ()
        if req.command_id == 'design.apply_pbo_location':
            _option, candidate = _target(source, {**params, 'generation_execution_id': params['base_execution_id']})
            original = next((x for x in source.checkpoint.nodes['pbo'].candidate_objects
                             if x.candidate_id == candidate), None)
            if original is None or params['stage_run_id'] != source.checkpoint.nodes['pbo'].stage_run.stage_run_id:
                raise SceneError('CAPABILITY_UNAVAILABLE', reason='PBO_OVERRIDE_TARGET_UNSUPPORTED')
            if fingerprint(original.to_record()) != params['before_proposal_digest']:
                raise SceneError('VERSION_CONFLICT', reason='PBO_OVERRIDE_BEFORE_CHANGED')
            overrides = (PboLocationOverride(
                candidate_id=candidate, before_proposal_digest=params['before_proposal_digest'],
                source_input_binding=previous.input_binding, source_checkpoint_digest=previous.content_digest,
                crs=params['crs'], x=params['x'], y=params['y'], actor=self.actor_id,
                reason=params['reason'], decided_at=now,
            ),)
            changed = ()
        return generate_overridden_staged(request, previous=previous, changed_stages=changed,
                                          decisions=decisions, overrides=overrides)

    def _extension_plan(self, req, snapshot, params):
        if req.command_id == 'design.apply_pbo_location':
            native = self._native()
            if any(candidate.design_status.value in {'NEEDS_INFORMATION', 'REJECTED'}
                   for option in native.workspace.options
                   for scene in (native.scenario(option.option_key),)
                   for candidate in (*scene.candidate_objects, *scene.candidate_relations)):
                raise SceneError('CAPABILITY_UNAVAILABLE', reason='PBO_NATIVE_REVIEW_SCOPE_ADAPTER_REQUIRED')
        if req.command_id == 'review.unlock_persisted' and params['generation_execution_id'] is None:
            from .coordinated_locks import _generations

            option, candidate = self._resolve(params['candidate_uuid'], snapshot)
            for source in _generations(self):
                scene_id = next((x.scenario.scenario_id for x in source.workspace.options if x.option_key == option), None)
                if any(scene.scenario_id == scene_id and candidate in scene.metadata.get('staged_manual_locks', {})
                       for scene in source.reviewed.scenarios):
                    raise SceneError('CAPABILITY_UNAVAILABLE', reason='COORDINATED_LOCK_RELEASE_REQUIRED')
        if req.command_id in {'review.release_locks', 'review.undo_lock_release'}:
            from .coordinated_locks import release_plan, undo_plan

            semantic, diff = (release_plan if req.command_id == 'review.release_locks' else undo_plan)(
                self, req, snapshot, params,
            )
        else:
            semantic, diff = super()._extension_plan(req, snapshot, params)
        if req.command_id in GENERATION_COMMANDS or req.command_id in PLANNING_PARAMETERS:
            semantic['working_state'].setdefault('stage_reviews', {})['control_contract'] = '1.10'
        if req.command_id == 'design.apply_pbo_location':
            source = self._generation_source(params['base_execution_id'])
            candidate = _target(source, params)[1]
            before = next(x for x in source.checkpoint.nodes['pbo'].candidate_objects if x.candidate_id == candidate)
            semantic['working_state']['stage_reviews'].setdefault('pbo_locations', []).append({
                'request_id': str(req.request_id), 'source': source_pointer(source),
                'generation_ref': semantic['regeneration']['generation_ref'], 'candidate_id': candidate,
                'actor': self.actor_id, 'reason': params['reason'],
            })
            diff.append(Change(
                operation='UPDATE', target={'fw_uuid': params['candidate_uuid'], 'object_type': 'BOITE'},
                field='$pbo_location', before={'proposal': before.to_record(), 'source': source_pointer(source)},
                after={'x': params['x'], 'y': params['y'], 'crs': params['crs'],
                       'scope': 'ALL_OCCURRENCES', 'construction_grade': False,
                       'affected_candidate_uuids': sorted(item['candidate_uuid']
                           for entries in source.binding['candidate_identity_map'].values()
                           for key, item in entries.items() if key == candidate),
                       'generation': semantic['regeneration']},
            ))
        return semantic, diff

    def _prepare_extension_transaction(self, req, snapshot, params, semantic):
        if 'coordinated_locks' in semantic:
            from .coordinated_locks import prepare_transactions

            return prepare_transactions(self, semantic)
        return super()._prepare_extension_transaction(req, snapshot, params, semantic)

    def _finish_extension(self, record):
        if 'coordinated_locks' in record['plan']['native_semantic']:
            from .coordinated_locks import finish

            return finish(self, record)
        return super()._finish_extension(record)

    def _known_generation_events(self, generation_execution_id, workspace):
        from .coordinated_locks import known_generation_events

        return known_generation_events(self, str(generation_execution_id), workspace)

    def read_generation(self, request):
        req = None
        try:
            req = self.request_type.model_validate(request)
            if req.command_id == 'review.read_lock_proofs':
                from .planning_proofs import read_proofs

                return read_proofs(self, req)
            result = self._read_generation_details(req)
            if result.status == 'SUCCEEDED':
                self._guard(req, self.read_snapshot())
            return result
        except (ValueError, TypeError, OSError) as exc:
            return self._fail(req, exc)

    def _read_generation_details(self, request):
        result = super().read_generation(request)
        if result.status != 'SUCCEEDED':
            return result
        source = self._generation_source(result.data['generation_execution_id'])
        pointer = source_pointer(source)
        snapshot = self.read_snapshot()
        checkpoint = with_stage_decisions(source.checkpoint, decisions=review_decisions(
            self, source.checkpoint, snapshot, for_read=True,
        ))
        pbos = {x.candidate_id: x for x in checkpoint.nodes['pbo'].candidate_objects}
        for item in result.data['items']:
            candidate = pbos.get(item['native_candidate_id'])
            origin = active_record(checkpoint, snapshot, item['native_candidate_id'])
            item.update(
                algorithm_proposal_digest=fingerprint(candidate.to_record()) if candidate else None,
                algorithm_geometry_wkb=candidate.proposed_geometry.wkb_hex if candidate else None,
                algorithm_crs=str(checkpoint.nodes['planner'].public_layers['IMB'].crs) if candidate else None,
                stage_lock_digest=fingerprint(origin) if origin else None,
            )
        check_source_pointer(self, pointer)
        result.data = PlanningGenerationReadData.model_validate(result.data).to_record()
        return result

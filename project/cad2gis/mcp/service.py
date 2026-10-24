"""Protocol-independent local tool dispatch. No model or HTTP service involved."""
from copy import deepcopy
from pathlib import Path

from pydantic import ValidationError

from . import contracts as c
from .delivery import LAYERS
from .evidence import feature_evidence, review_findings
from .jobs import JobManager
from .operations import configuration_digest, dwg_available, prepare_request
from .storage import read_artifact, verified_artifact

TOOLS = {
    'cad2gis_get_capabilities': c.CapabilitiesArguments,
    'cad2gis_inspect_drawing': c.InspectArguments,
    'cad2gis_start_conversion': c.ConvertArguments,
    'cad2gis_get_job': c.JobArguments,
    'cad2gis_cancel_job': c.CancelArguments,
    'cad2gis_read_artifact': c.ReadArguments,
    'cad2gis_run_review': c.ReviewArguments,
    'cad2gis_get_review_findings': c.FindingArguments,
    'cad2gis_get_feature_evidence': c.FeatureArguments,
    'cad2gis_match_terms': c.MatchTermsArguments,
    'cad2gis_get_review_plan': c.ReviewPlanArguments,
    'cad2gis_get_source_evidence': c.SourceEvidenceArguments,
}


class LocalToolchain:
    def __init__(self, settings):
        self.settings = settings
        self.jobs = JobManager(settings)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self.jobs.close()

    def capabilities(self):
        from cad2gis.runtime_paths import find_qgis_python
        from cad2gis.commands import descriptors
        from cad2gis.version import __version__
        try:
            qgis = dict(available=True, path=str(find_qgis_python()))
        except FileNotFoundError:
            qgis = dict(available=False, path=None)
        dwg = dwg_available()
        return dict(contract_version='1.0', product_version=__version__,
                    transport='stdio', formats=['dwg', 'dxf'],
                    output_formats=['gpkg', 'shapefile', 'geojson'], layers=list(LAYERS),
                    profiles=list(self.settings.profiles), review_profiles=['eight_layer', 'morocco', 'indonesia'],
                    dwg_converter=dict(available=dwg, license_verified=False), qgis=qgis,
                    configuration_sha256=configuration_digest(), requires_local_model=False,
                    gaps=([] if dwg else ['DWG converter unavailable']) + ([] if qgis['available'] else ['QGIS packaging unavailable']),
                    g0=dict(catalog_version='1.0', maturity='MOCK_ONLY',
                            descriptor_count=len(descriptors()), exposed_commands=[]),
                    semantic_normalization=dict(tool='cad2gis_match_terms',
                        mode='CANDIDATES_ONLY', automatic_acceptance=False),
                    review_assistance=dict(tool='cad2gis_get_review_plan',
                        mode='EVIDENCE_BOUND_TRIAGE', automatic_apply=False),
                    project_commands=dict(contract_version='1.12',
                        requires_trusted_host_registration=True, exposed_commands=[]),
                    limitations=['Unknown CRS is not inferred; use documented or user-provided evidence.',
                                 'Successful execution is not engineering approval.',
                                 'G0 mock providers are not production conversion tools.'])

    def completed(self, job_id, kind):
        state = self.jobs.get(job_id)
        if state['kind'] != kind or state['status'] != 'SUCCEEDED':
            raise c.ToolError('JOB_NOT_READY', f'A successful {kind} job is required')
        for record in state['artifacts']:
            verified_artifact(Path(state['output_dir']), record)
        return state

    def call(self, name, arguments):
        try:
            if name not in TOOLS:
                raise c.ToolError('TOOL_NOT_FOUND', name)
            args = TOOLS[name].model_validate(arguments).model_dump(exclude_none=True)
            if name == 'cad2gis_get_capabilities':
                data = self.capabilities()
            elif name == 'cad2gis_match_terms':
                from .semantics import match_terms
                data = match_terms(**args)
            elif name in ('cad2gis_inspect_drawing', 'cad2gis_start_conversion'):
                kind = 'INSPECT' if name.endswith('inspect_drawing') else 'CONVERT'
                request = prepare_request(self.settings, kind, args)
                data = self.jobs.submit(kind, request, args.get('request_key'))
            elif name == 'cad2gis_get_job':
                data = self.jobs.get(**args)
            elif name == 'cad2gis_cancel_job':
                data = self.jobs.cancel(**args)
            elif name == 'cad2gis_read_artifact':
                state = self.jobs.get(args['job_id'])
                record = next((r for r in state['artifacts'] if r['artifact_id'] == args['artifact_id']), None)
                if record is None:
                    raise c.ToolError('ARTIFACT_NOT_FOUND', 'Unknown artifact for this job')
                data = read_artifact(Path(state['output_dir']), record, args['offset'], args['limit'])
            elif name == 'cad2gis_run_review':
                state = self.completed(args['conversion_job_id'], 'CONVERT')
                if not any(r['relative_path'].startswith('gpkg/') and r['relative_path'].endswith('.gpkg') for r in state['artifacts']):
                    raise c.ToolError('REVIEW_FAILED', 'Review requires a GeoPackage conversion')
                request = dict(conversion_job_id=state['job_id'], source_output=state['output_dir'],
                               source_artifacts=state['artifacts'], configuration_sha256=configuration_digest())
                if args.get('review_profile_id'):
                    request['review_profile_id'] = args['review_profile_id']
                data = self.jobs.submit('REVIEW', request, args.get('request_key'))
            elif name == 'cad2gis_get_review_findings':
                state = self.completed(args.pop('review_job_id'), 'REVIEW')
                data = review_findings(state['output_dir'], args)
                data['metrics'] = state['result']['summary']['metrics']
                self.completed(state['job_id'], 'REVIEW')
            elif name == 'cad2gis_get_review_plan':
                import hashlib
                import json
                from .evidence import review_summary
                from cad2gis.agent.review_plan import build_review_plan
                state = self.completed(args.pop('review_job_id'), 'REVIEW')
                summary = review_summary(state['output_dir'])
                manifest = json.loads((Path(state['output_dir']) / 'conversion_manifest.json').read_text(encoding='utf-8'))
                data = build_review_plan(summary['findings'], evaluations=summary['evaluations'],
                    source_audit=manifest.get('source_audit'),
                    binding=dict(review_job_id=state['job_id'], conversion_job_id=state['result']['conversion_job_id'],
                        source_sha256=manifest['source']['sha256'],
                        artifacts_sha256=hashlib.sha256(json.dumps(
                            {r['artifact_id']: r['sha256'] for r in state['artifacts']}, sort_keys=True).encode()).hexdigest()), **args)
                for item in data['items']:
                    if item['status'] in {'FAIL', 'ERROR', 'UNVERIFIABLE'} and not item['rule_id'].startswith('SOURCE:'):
                        item['detail_query'] = dict(tool='cad2gis_get_review_findings', arguments=dict(
                            review_job_id=state['job_id'], rule_id=item['rule_id'], status=item['status']))
                self.completed(state['job_id'], 'REVIEW')
            elif name == 'cad2gis_get_source_evidence':
                from .evidence import source_evidence
                state = self.completed(args.pop('conversion_job_id'), 'CONVERT')
                data = source_evidence(state['output_dir'], args.pop('layer'), args)
                self.completed(state['job_id'], 'CONVERT')
                data['conversion_job_id'] = state['job_id']
            else:
                state = self.completed(args.pop('conversion_job_id'), 'CONVERT')
                data = feature_evidence(state['output_dir'], args.pop('layer'), args)
                self.completed(state['job_id'], 'CONVERT')
                data['conversion_job_id'] = state['job_id']
                with self.jobs.condition:
                    reviews = [deepcopy(s) for s in self.jobs.states.values()
                               if s['kind'] == 'REVIEW' and s['status'] == 'SUCCEEDED'
                               and s['result']['conversion_job_id'] == state['job_id']]
                data['related_review_resources'] = [f"cad2gis://reviews/{r['job_id']}/summary" for r in reviews]
            job_id = data.get('job_id') if isinstance(data, dict) else None
            return c.envelope(data, job_id=job_id)
        except ValidationError as exc:
            return c.envelope(error=c.ToolError('INVALID_ARGUMENTS', str(exc)))
        except c.ToolError as exc:
            return c.envelope(error=exc)

    def manifest(self, job_id):
        state = self.jobs.get(job_id)
        record = next((r for r in state['artifacts'] if r['relative_path'] == 'conversion_manifest.json'), None)
        if record is None:
            raise c.ToolError('JOB_NOT_READY', 'No registered conversion manifest')
        # Resource remains bounded; a complete manifest can be paged with read_artifact.
        return c.envelope(read_artifact(Path(state['output_dir']), record, limit=65536), job_id=job_id)

    def summary(self, review_job_id):
        state = self.completed(review_job_id, 'REVIEW')
        result = c.envelope(state['result']['summary'], job_id=review_job_id)
        self.completed(review_job_id, 'REVIEW')
        return result

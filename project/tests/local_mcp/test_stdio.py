import asyncio
import json
import os
from pathlib import Path
import sys
import time
import subprocess

import pytest

pytest.importorskip('mcp')
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from cad2gis.mcp.storage import McpSettings, PROJECT_ROOT, file_digest


def parameters(root, state):
    return StdioServerParameters(command=sys.executable, args=[
        '-m', 'services.mcp_server', '--transport', 'stdio',
        '--input-root', str(root), '--state-root', str(state)],
        cwd=str(PROJECT_ROOT), env={**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONUTF8': '1'})


async def call(client, suffix, **arguments):
    result = await client.call_tool('cad2gis_' + suffix, arguments)
    payload = result.structured_content
    assert isinstance(payload, dict), result
    assert payload['contract_version'] == '1.0'
    assert result.is_error == (not payload['ok'])
    return payload


async def wait_job(client, job_id):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        record = (await call(client, 'get_job', job_id=job_id))['data']
        if record['status'] in {'SUCCEEDED', 'FAILED', 'CANCELLED', 'INTERRUPTED'}:
            return record
        await asyncio.sleep(.05)
    raise AssertionError('Job did not finish')


def test_service_dispatch_and_strict_validation(tmp_path):
    from cad2gis.mcp.service import LocalToolchain
    with LocalToolchain(McpSettings((tmp_path,), tmp_path / 'state')) as service:
        invalid = service.call('cad2gis_get_job', dict(job_id='absent', limit='2'))
        assert invalid['error']['code'] == 'INVALID_ARGUMENTS'
        assert service.call('cad2gis_get_capabilities', dict(extra=True))['ok'] is False
        assert service.call('cad2gis_get_job', dict(job_id='absent'))['error']['code'] == 'JOB_NOT_FOUND'
        assert service.call('cad2gis_get_review_findings', dict(review_job_id='absent', status='UNKNOWN'))['error']['code'] == 'INVALID_ARGUMENTS'


def test_feature_mutation_during_query_does_not_return_unregistered_evidence(small_dxf, tmp_path, monkeypatch):
    from cad2gis.mcp import service as module
    with module.LocalToolchain(McpSettings((tmp_path,), tmp_path / 'state')) as service:
        submitted = service.call('cad2gis_start_conversion', dict(input_path=small_dxf))
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            state = service.jobs.get(submitted['job_id'])
            if state['status'] == 'SUCCEEDED':
                break
            time.sleep(.05)
        original = module.feature_evidence

        def change_during_query(root, layer, selectors):
            result = original(root, layer, selectors)
            gpkg = next((Path(root) / 'gpkg').glob('*.gpkg'))
            with gpkg.open('ab') as stream:
                stream.write(b'changed-during-query')
            return result

        monkeypatch.setattr(module, 'feature_evidence', change_during_query)
        layer = next(name for name, count in state['result']['summary']['layer_counts'].items() if count and name in module.LAYERS)
        import pyogrio
        gpkg = next((Path(state['output_dir']) / 'gpkg').glob('*.gpkg'))
        fid = int(pyogrio.read_dataframe(gpkg, layer=layer, fid_as_index=True).index[0])
        result = service.call('cad2gis_get_feature_evidence', dict(conversion_job_id=state['job_id'], layer=layer, feature_id=fid))
        assert result['ok'] is False, result
        assert result['error']['code'] == 'ARTIFACT_CHANGED'


def test_real_sdk_stdio_full_dxf_workflow(small_dxf, tmp_path):
    source_hash = file_digest(Path(small_dxf))

    async def scenario():
        async with Client(parameters(tmp_path, tmp_path / 'state')) as client:
            catalog = (await client.list_tools()).tools
            assert {tool.name for tool in catalog} == {
                'cad2gis_' + name for name in ('get_capabilities', 'inspect_drawing', 'start_conversion',
                    'get_job', 'cancel_job', 'read_artifact', 'run_review', 'get_review_findings',
                    'get_feature_evidence', 'match_terms', 'get_review_plan', 'get_source_evidence')}
            assert all(tool.input_schema['additionalProperties'] is False for tool in catalog)
            for tool in catalog:
                schema = tool.output_schema
                assert schema['properties']['data'] != {}
                assert 'ErrorRecord' in schema.get('$defs', {})
                assert set(schema['$defs']['ErrorRecord']['required']) >= {'code', 'message', 'retryable', 'required_information'}
            assert next(tool for tool in catalog if tool.name.endswith('run_review')).annotations.read_only_hint is False
            assert len((await client.list_resources()).resources) == 1
            assert len((await client.list_resource_templates()).resource_templates) == 2
            caps = (await call(client, 'get_capabilities'))['data']
            assert caps['g0']['maturity'] == 'MOCK_ONLY'
            assert caps['requires_local_model'] is False
            terms = (await call(client, 'match_terms', terms=['PBO'], source_field='text_content'))['data']
            assert terms['status'] == 'REVIEW_REQUIRED'
            assert terms['formal_output_modified'] is False
            assert terms['items'][0]['raw_value'] == 'PBO'
            assert terms['items'][0]['candidates']
            resource = await client.read_resource('cad2gis://capabilities')
            assert json.loads(resource.contents[0].text)['data']['g0'] == caps['g0']
            invalid = await call(client, 'get_job', job_id='missing', limit='2')
            assert invalid['ok'] is False
            assert (await call(client, 'get_capabilities', unexpected=True))['ok'] is False
            missing = await call(client, 'inspect_drawing', input_path=str(tmp_path / 'absent.dxf'))
            assert missing['error']['code'] == 'INPUT_NOT_FOUND'
            inspection = await call(client, 'inspect_drawing', input_path=small_dxf)
            inspected = await wait_job(client, inspection['job_id'])
            assert inspected['status'] == 'SUCCEEDED', inspected
            assert inspected['result']['inspection']['source_sha256'].lower() == source_hash
            submitted = await call(client, 'start_conversion', input_path=small_dxf, request_key='one')
            assert (await call(client, 'start_conversion', input_path=small_dxf, request_key='one'))['job_id'] == submitted['job_id']
            converted = await wait_job(client, submitted['job_id'])
            assert converted['status'] == 'SUCCEEDED', converted
            manifest = next(a for a in converted['artifacts'] if a['relative_path'] == 'conversion_manifest.json')
            read = await call(client, 'read_artifact', job_id=converted['job_id'], artifact_id=manifest['artifact_id'])
            assert read['data']['trust'] == 'source_content'
            # Real source/workflow evidence can exceed one 16 KiB page. Read
            # the published cursor contract instead of parsing a JSON fragment.
            chunks = [read['data']['text']]
            while read['data']['has_more']:
                offset = read['data']['next_offset']
                read = await call(client, 'read_artifact', job_id=converted['job_id'],
                                  artifact_id=manifest['artifact_id'], offset=offset)
                assert read['data']['next_offset'] > offset
                chunks.append(read['data']['text'])
            assert json.loads(''.join(chunks))['layer_counts'] == converted['result']['summary']['layer_counts']
            resource = await client.read_resource(f"cad2gis://jobs/{converted['job_id']}/manifest")
            assert json.loads(resource.contents[0].text)['ok'] is True
            layer = next(name for name, count in converted['result']['summary']['layer_counts'].items() if count and name in caps['layers'])
            import pyogrio
            package = next(a for a in converted['artifacts'] if a['relative_path'].startswith('gpkg/') and a['relative_path'].endswith('.gpkg'))
            fid = int(pyogrio.read_dataframe(Path(converted['output_dir']) / package['relative_path'], layer=layer, fid_as_index=True).index[0])
            evidence = await call(client, 'get_feature_evidence', conversion_job_id=converted['job_id'], layer=layer, feature_id=fid)
            assert evidence['data']['artifact_sha256'] == package['sha256']
            for kind in ('source','dimensions','lengths'):
                source_evidence = await call(client, 'get_source_evidence', conversion_job_id=converted['job_id'], layer=layer, feature_id=fid, kind=kind, limit=1)
                assert source_evidence['ok'], source_evidence
                assert source_evidence['data']['engineering_approval'] is False
                assert len(source_evidence['data']['items']) <= 1
            before = file_digest(Path(converted['output_dir']) / manifest['relative_path'])
            review = await call(client, 'run_review', conversion_job_id=converted['job_id'])
            reviewed = await wait_job(client, review['job_id'])
            assert reviewed['status'] == 'SUCCEEDED', reviewed
            findings = await call(client, 'get_review_findings', review_job_id=review['job_id'], limit=1)
            assert findings['data']['total'] > 0
            assert len(findings['data']['items']) == 1
            plan = await call(client, 'get_review_plan', review_job_id=review['job_id'], limit=1)
            assert plan['ok'] and plan['data']['total'] > 0
            assert plan['data']['binding']['conversion_job_id'] == converted['job_id']
            assert plan['data']['engineering_approval'] is False
            assert plan['data']['formal_output_modified'] is False
            assert len(plan['data']['items']) == 1
            summary = await client.read_resource(f"cad2gis://reviews/{review['job_id']}/summary")
            assert json.loads(summary.contents[0].text)['data']['decision_revision'] == 0
            assert file_digest(Path(converted['output_dir']) / manifest['relative_path']) == before
            assert (await call(client, 'cancel_job', job_id=converted['job_id']))['data']['status'] == 'SUCCEEDED'
            package_path = Path(converted['output_dir']) / package['relative_path']
            with package_path.open('ab') as stream:
                stream.write(b'altered')
            changed = await call(client, 'get_feature_evidence', conversion_job_id=converted['job_id'], layer=layer, feature_id=fid)
            assert changed['error']['code'] == 'ARTIFACT_CHANGED'
        assert file_digest(Path(small_dxf)) == source_hash
    asyncio.run(scenario())


def test_disconnect_releases_state_lock_and_recovers_jobs(small_dxf, tmp_path):
    async def scenario():
        state = tmp_path / 'state'
        async with Client(parameters(tmp_path, state)) as client:
            job = await call(client, 'start_conversion', input_path=small_dxf)
        from cad2gis.mcp.jobs import JobManager
        with JobManager(McpSettings((tmp_path,), state)) as manager:
            record = manager.get(job['job_id'])
            assert record['status'] in {'CANCELLED', 'INTERRUPTED', 'SUCCEEDED'}
    asyncio.run(scenario())


def test_sdk_cancellation_is_idempotent(small_dxf, tmp_path):
    async def scenario():
        async with Client(parameters(tmp_path, tmp_path / 'state')) as client:
            first = await call(client, 'start_conversion', input_path=small_dxf)
            second = await call(client, 'start_conversion', input_path=small_dxf)
            await call(client, 'cancel_job', job_id=second['job_id'])
            done = await wait_job(client, second['job_id'])
            assert done['status'] == 'CANCELLED', done
            assert (await call(client, 'cancel_job', job_id=second['job_id']))['data']['status'] == 'CANCELLED'
            await call(client, 'cancel_job', job_id=first['job_id'])
    asyncio.run(scenario())


@pytest.mark.parametrize('valid', [True, False])
def test_smoke_runner_exit_contract(small_dxf, tmp_path, valid):
    report = tmp_path / 'smoke.json'
    process = subprocess.run([sys.executable, str(PROJECT_ROOT / 'scripts/smoke_local_mcp.py'),
        '--input', small_dxf if valid else str(tmp_path / 'missing.dxf'),
        '--state-root', str(tmp_path / 'smoke-state'), '--report', str(report)],
        cwd=PROJECT_ROOT, capture_output=True, encoding='utf-8', errors='replace', timeout=90)
    assert process.returncode == (0 if valid else 1), process.stderr
    payload = json.loads(report.read_text(encoding='utf-8'))
    assert payload['ok'] is valid
    if valid:
        assert payload['source_unchanged'] is True
        assert payload['conversion']['status'] == 'SUCCEEDED'
        assert payload['review']['status'] == 'SUCCEEDED'
    else:
        assert 'INPUT_NOT_FOUND' in payload['error']

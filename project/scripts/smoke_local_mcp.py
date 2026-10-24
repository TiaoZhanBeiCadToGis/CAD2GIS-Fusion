"""Real SDK/stdio acceptance runner, not a model-agent demonstration."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import traceback
from uuid import uuid4

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

from cad2gis.mcp.storage import atomic_json, file_digest


def fingerprint(root):
    root = Path(root).resolve(strict=True)
    return {p.relative_to(root).as_posix(): file_digest(p) for p in sorted(root.rglob('*')) if p.is_file()}


def error_text(exc):
    if isinstance(exc, BaseExceptionGroup):
        return '; '.join(error_text(child) for child in exc.exceptions)
    return str(exc)


async def exercise(args, source, report):
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    params = StdioServerParameters(command=sys.executable,
        args=['-m', 'services.mcp_server', '--transport', 'stdio', '--input-root', str(source.parent),
              '--state-root', str(args.state_root.resolve())], cwd=str(PROJECT),
        env={**os.environ, 'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8'})

    async def call(client, name, **arguments):
        result = await client.call_tool('cad2gis_' + name, arguments)
        payload = result.structured_content
        if not isinstance(payload, dict) or not payload.get('ok') or result.is_error:
            raise RuntimeError(json.dumps(payload, ensure_ascii=False))
        return payload

    async def wait(client, job_id):
        deadline = time.monotonic() + args.timeout
        after_event = 0
        while time.monotonic() < deadline:
            state = (await call(client, 'get_job', job_id=job_id, after_event=after_event))['data']
            for event in state['events']:
                print(f"{job_id}: {event.get('message', '')}", file=sys.stderr)
            after_event = state['next_event']
            if state['status'] in {'SUCCEEDED', 'FAILED', 'CANCELLED', 'INTERRUPTED'}:
                return state
            await asyncio.sleep(.2)
        await call(client, 'cancel_job', job_id=job_id)
        raise RuntimeError('Smoke client deadline exceeded; cancellation requested')

    async with Client(params, read_timeout_seconds=60) as client:
        report['capabilities'] = (await call(client, 'get_capabilities'))['data']
        inspection = await call(client, 'inspect_drawing', input_path=str(source))
        report['inspection'] = await wait(client, inspection['job_id'])
        if report['inspection']['status'] != 'SUCCEEDED':
            raise RuntimeError(json.dumps(report['inspection']['error'], ensure_ascii=False))
        arguments = dict(input_path=str(source), delivery=args.delivery)
        for name in ('source_epsg', 'target_epsg'):
            if getattr(args, name) is not None:
                arguments[name] = getattr(args, name)
        conversion = await call(client, 'start_conversion', **arguments)
        report['conversion'] = state = await wait(client, conversion['job_id'])
        if state['status'] != 'SUCCEEDED':
            raise RuntimeError(json.dumps(state['error'], ensure_ascii=False))
        manifest = next(r for r in state['artifacts'] if r['relative_path'] == 'conversion_manifest.json')
        report['manifest_page'] = (await call(client, 'read_artifact', job_id=state['job_id'], artifact_id=manifest['artifact_id'], limit=65536))['data']
        review = await call(client, 'run_review', conversion_job_id=state['job_id'])
        report['review'] = reviewed = await wait(client, review['job_id'])
        if reviewed['status'] != 'SUCCEEDED':
            raise RuntimeError(json.dumps(reviewed['error'], ensure_ascii=False))
        report['findings_page'] = (await call(client, 'get_review_findings', review_job_id=review['job_id'], limit=3))['data']
        report['review_plan'] = (await call(client, 'get_review_plan', review_job_id=review['job_id']))['data']
        assert report['review_plan']['engineering_approval'] is False
        assert report['review_plan']['formal_output_modified'] is False
        report['summary_resource'] = json.loads((await client.read_resource(f"cad2gis://reviews/{review['job_id']}/summary")).contents[0].text)
        # Use an actual stored FID, never assume numbering starts at zero/one.
        import pyogrio
        package = next(r for r in state['artifacts'] if r['relative_path'].startswith('gpkg/') and r['relative_path'].endswith('.gpkg'))
        gpkg = Path(state['output_dir']) / package['relative_path']
        for layer, _ in pyogrio.list_layers(gpkg):
            if layer not in report['capabilities']['layers']:
                continue
            frame = pyogrio.read_dataframe(gpkg, layer=layer, fid_as_index=True, read_geometry=False)
            if len(frame):
                report['feature_evidence'] = (await call(client, 'get_feature_evidence', conversion_job_id=state['job_id'], layer=str(layer), feature_id=int(frame.index[0])))['data']
                report['source_evidence'] = {}
                for kind in ('source','dimensions','lengths'):
                    report['source_evidence'][kind] = (await call(client, 'get_source_evidence', conversion_job_id=state['job_id'], layer=str(layer), feature_id=int(frame.index[0]), kind=kind, limit=3))['data']
                break


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, help='Omit for a generated DXF smoke input')
    parser.add_argument('--state-root', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--protected-root', type=Path, action='append', default=[])
    parser.add_argument('--delivery', choices=['gis', 'qgis_project'], default='gis')
    parser.add_argument('--source-epsg', type=int)
    parser.add_argument('--target-epsg', type=int)
    parser.add_argument('--timeout', type=float, default=1800)
    args = parser.parse_args(argv)
    report, before, source, source_before = dict(ok=False), {}, None, None
    try:
        args.state_root.mkdir(parents=True, exist_ok=True)
        source = args.input.resolve() if args.input else args.state_root.resolve() / f'smoke-{uuid4().hex}.dxf'
        destination = args.report.resolve()
        if destination == source or destination.is_relative_to(PROJECT / 'data/output/final'):
            raise ValueError('Report must not overwrite source or formal outputs')
        for root in args.protected_root:
            if destination.is_relative_to(root.resolve()) or args.state_root.resolve().is_relative_to(root.resolve()):
                raise ValueError('State/report must be outside protected roots')
            before[str(root.resolve())] = fingerprint(root)
        if args.input is None:
            import ezdxf
            document = ezdxf.new('R2013')
            for layer in ('IMB', 'CABLE', 'SITE'):
                document.layers.new(layer)
            document.modelspace().add_point((0, 0), dxfattribs=dict(layer='SITE'))
            document.modelspace().add_point((10, 0), dxfattribs=dict(layer='IMB'))
            document.modelspace().add_line((0, 0), (10, 0), dxfattribs=dict(layer='CABLE'))
            document.saveas(source)
        if source.is_file():
            source_before = file_digest(source)
        asyncio.run(exercise(args, source, report))
        report['ok'] = True
    except Exception as exc:
        report['error'] = error_text(exc)
        traceback.print_exc(file=sys.stderr)
    finally:
        if source_before is not None:
            report['source_sha256'] = source_before
            report['source_unchanged'] = source.is_file() and file_digest(source) == source_before
            report['ok'] &= report['source_unchanged']
        report['protected_roots'] = []
        for root, records in before.items():
            current = fingerprint(root)
            unchanged = current == records
            report['ok'] &= unchanged
            report['protected_roots'].append(dict(path=root, files=len(records), unchanged=unchanged,
                sha256=hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest()))
        # Never write if the requested report itself targets protected evidence.
        if source is not None and args.report.resolve() != source and not any(args.report.resolve().is_relative_to(root.resolve()) for root in args.protected_root) and not args.report.resolve().is_relative_to(PROJECT / 'data/output/final'):
            atomic_json(args.report, report)
    print(json.dumps(dict(ok=report['ok'], report=str(args.report.resolve())), ensure_ascii=False))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

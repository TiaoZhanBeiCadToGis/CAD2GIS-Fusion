"""Native generic-project UI -> real QProcess -> dual native candidate smoke.

Uses only synthetic local data and an isolated QGIS profile/registry. No solver
or importer mocks, network requests, installed-plugin writes, or user windows.

Run with QGIS Python after updating the supplied isolated plugin package::

    python-qgis-ltr.bat test_generic_plugin_end_to_end.py \
      --plugin-root C:/isolated/fiberweave --output C:/isolated/e2e
"""
import argparse
from datetime import datetime, timezone
import gc
import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback


def write(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), 'utf-8')


def read(path):
    return json.loads(Path(path).read_text('utf-8-sig'))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def synthetic_request(output):
    """Two independent FTTH service districts near UTM 48S's central meridian."""
    def point(code, x, y, **properties):
        return {'type': 'Feature', 'geometry': {'type': 'Point', 'coordinates': [x, y]},
                'properties': {'CODE': code, **properties},
                '_source': {'kind': 'SYNTHETIC_UI_E2E_FIXTURE', 'survey_claimed': False}}
    def rectangle(code, left, bottom, right, top):
        return {'type': 'Feature', 'properties': {'CODE': code}, 'geometry': {'type': 'Polygon',
            'coordinates': [[[left, bottom], [right, bottom], [right, top], [left, top], [left, bottom]]]}}
    layers = {name: [] for name in ('SITE', 'BOITE', 'PTECH', 'IMB', 'CABLE', 'INFRASTRUCTURE', 'ZPM', 'ZNRO')}
    buildings, bindings = [], []
    for index, (bottom, demand) in enumerate(((9200008, 5), (9200040, 7)), 1):
        pm, imb, pbo = 'UTM48S_PM_%s' % index, 'UTM48S_IMB_%s' % index, 'UTM48S_PBO_%s' % index
        layers['SITE'].append(point(pm, 500000, bottom + 4, TYPE='PM'))
        layers['IMB'].append(point(imb, 500028, bottom + 4, NB_LOC_TOT=demand, BPE_CODE=pbo))
        layers['BOITE'].append(point(pbo, 500025, bottom + 1, TYPE='PBO', CAPACITE=12,
                                     REF_PM=pm, MODE_POSE='IMMEUBLE'))
        buildings.append(rectangle(imb, 500024, bottom, 500032, bottom + 8))
        bindings.append({'imb_code': imb, 'pbo_code': pbo, 'pm_code': pm,
                         'is_entry': True, 'allocated_units': demand,
                         '_source': {'kind': 'SYNTHETIC_EXPLICIT_SERVICE_ASSIGNMENT'}})
    return {'project_id': 'Synthetic_UTM48S_TwoPM', 'name': '合成通用项目 · 双 PM · UTM 48S',
        'output_directory': str(Path(output) / 'imported-project'), 'crs': 'EPSG:32748',
        'metric_crs': 'EPSG:32748', 'layers': layers,
        'surfaces': {'crs': 'EPSG:32748', 'layers': {'buildings': buildings,
            'roads': [rectangle('SYNTHETIC_ROAD', 499990, 9199980, 499995, 9200080)],
            'design_scope': [rectangle('SYNTHETIC_SCOPE', 499980, 9199980, 500070, 9200080)]}},
        'service_bindings': bindings, 'groups': [],
        'settings': {'confirmed_inputs': True, 'allow_generated_indoor_plan': True,
            'no_roads_confirmed': False, 'allow_shared_boundary_entry': False, 'currency': 'CNY',
            'price_catalog': {'currency': 'CNY', 'basis': 'SYNTHETIC_E2E_TEST_PRICES_NOT_MARKET_QUOTES',
                'infrastructure': {'SOUTERRAIN': 100., 'COLONNE MONTANTE': 20., 'IMMEUBLE': 20., 'FACADE': 20.},
                'cable': {'1': 2., '12': 4., '24': 6., '48': 8., '72': 10., '144': 14., '288': 20.},
                'pbo': {'12': 100., '24': 180.},
                'ptech': {'CHAMBRE': 800., 'IMMEUBLE': 50., 'ANCRAGE FACADE': 30.},
                'pm': [[256, 5000.], [512, 8000.], [1024, 12000.], [2048, 18000.]], 'bpe_per_144': 250.}},
        'fixture_provenance': {'kind': 'SYNTHETIC_RECTANGLES_AND_POINTS',
            'derived_from_user_plan': False, 'actual_field_survey_claimed': False}}


def check_candidates(job, source):
    """Reopen native files and independently check identity/demand/root/schema."""
    from qgis.core import QgsProject
    from shapely.geometry import shape
    from cad2gis.design.multisource_routing_job import verify_native_export
    proof = verify_native_export(job, require_results=True)
    assert proof['status'] == 'NATIVE_REOPEN_VERIFIED', proof
    source_original = read(job / 'source-bundle/data/project-input.json')['original']
    expected_demand = sum(row['properties']['NB_LOC_TOT'] for row in source['layers']['IMB'])
    result = {}
    for mode in ('COST', 'LENGTH'):
        directory = job / 'solve/delivery' / mode
        package = read(directory / 'design-records.json')
        account = read(directory / 'accounting.json')
        solver_proof = read(directory / 'solver-proof.json')
        indoor_audit = read(directory / 'indoor-audit.json')
        assert sum(len(fields) for fields in package['schema'].values()) == 141, mode
        assert set(package['layers']) == set(source['layers']), mode
        demand = sum(row['properties']['NB_LOC_TOT'] for row in package['layers']['IMB'])
        assert demand == expected_demand == 12, (mode, demand)
        assert solver_proof['status'] == 'PASS', solver_proof
        assert solver_proof['pm_count'] == 2, solver_proof
        assert solver_proof['all_districts_replayed_together'] is True, solver_proof
        assert account['currency'] == 'CNY', account
        fixed = solver_proof['fixed_source_identity']
        assert fixed['status'] == 'PASS' and fixed['source_positions_changed'] is False, fixed
        pbo_aliases = fixed['pbo_source_to_delivery']
        source_pbos = {row['properties']['CODE'] for row in source_original['layers']['BOITE']
                       if row['properties'].get('TYPE') == 'PBO'}
        assert set(pbo_aliases) == source_pbos, pbo_aliases
        assert len(set(pbo_aliases.values())) == len(source_pbos), pbo_aliases
        imb_aliases = indoor_audit.get('imb_code_aliases', {})
        for role in ('SITE', 'IMB', 'BOITE'):
            indexed = {row['properties']['CODE']: row for row in package['layers'][role]}
            for original in source_original['layers'][role]:
                source_code = original['properties']['CODE']
                code = (pbo_aliases.get(source_code, source_code) if role == 'BOITE' else
                        imb_aliases.get(source_code, source_code) if role == 'IMB' else source_code)
                assert code in indexed, (mode, role, code)
                assert shape(original['geometry']).equals_exact(shape(indexed[code]['geometry']), 1e-10), (mode, role, code)
                if role == 'IMB':
                    assert indexed[code]['properties']['NB_LOC_TOT'] == original['properties']['NB_LOC_TOT'], (mode, source_code)
        relationships = package['relationships']['premise_pbo']
        for binding in source['service_bindings']:
            matches = [row for row in relationships if row.get('source_pbo_code') == binding['pbo_code']]
            assert len(matches) == 1, (mode, binding, matches)
            row = matches[0]
            assert row['pbo_code'] == pbo_aliases[binding['pbo_code']], (mode, binding, row)
            assert row['premise_code'] == imb_aliases.get(binding['imb_code'], binding['imb_code']), (mode, binding, row)
            assert row['allocated_units'] == binding['allocated_units'], (mode, binding, row)
            delivered = next(item for item in package['layers']['BOITE'] if item['properties']['CODE'] == row['pbo_code'])
            assert delivered['properties']['REF_PM'] == binding['pm_code'], (mode, binding, delivered)
        opened = QgsProject()
        qgz = job / ('候选_' + mode + '.qgz')
        assert opened.read(str(qgz)), str(qgz)
        assert opened.crs().authid() == 'EPSG:32748', opened.crs().authid()
        invalid = [layer.name() for layer in opened.mapLayers().values() if not layer.isValid()]
        assert not invalid, invalid
        result[mode] = {'project': str(qgz), 'native_layer_count': len(opened.mapLayers()),
            'schema_fields': 141, 'demand_units': demand, 'pm_count': solver_proof['pm_count'],
            'fixed_pbo_source_to_delivery': pbo_aliases, 'imb_code_aliases': imb_aliases,
            'explicit_service_and_pm_assignment_verified': True,
            'currency': account['currency'], 'total_cost': account.get('total_cost', account.get('total_mad')),
            'length_objective_m': account['length_objective_m']}
        opened.clear(); del opened
    return result


def failure_logs(job):
    if not job or not Path(job).is_dir():
        return {}
    job = Path(job); result = {}
    for name in ('run-status.json', 'failure.json', 'stage-timings.json'):
        path = job / name
        if path.is_file():
            try:
                result[name] = read(path)
            except Exception:
                result[name] = path.read_text('utf-8', errors='replace')[-6000:]
    result['log_tails'] = {str(path.relative_to(job)): path.read_text('utf-8', errors='replace')[-6000:]
                           for path in sorted((job / 'logs').glob('*.log'))}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plugin-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--timeout-seconds', type=float, default=1800)
    args = parser.parse_args()
    package, out = args.plugin_root.resolve(), args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if (out / 'ui-e2e-report.json').exists():
        parser.error('--output 已有测试报告；请选择新的隔离输出目录，避免覆盖上轮证据')
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    os.environ['QGIS_CUSTOM_CONFIG_PATH'] = str(out / 'isolated-qgis-profile')
    os.environ['PYTHONIOENCODING'] = 'utf-8'
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    report = {'status': 'RUNNING', 'plugin_root': str(package), 'output': str(out),
        'started_utc': datetime.now(timezone.utc).isoformat(), 'solver_mocked': False,
        'user_qgis_changed': False, 'installed_plugin_modified': False, 'checks': []}
    app = owner = panel = dialog = None; callback_errors = []; messages = []; started = time.monotonic()
    try:
        required = ['engine/qgis_plugin/cad2gis_design/workbench/generic_project.py',
            'engine/qgis_plugin/cad2gis_design/workbench/multisource.py',
            'engine/cold_runtime/multisource_runtime/generic_project_job.py',
            'engine/cold_runtime/multisource_runtime/generic_project_replay.py']
        report['package_module_sha256'] = {name: sha(package / name) for name in required}
        sys.path.insert(0, str(package.parent))
        importlib.import_module(package.name + '.bootstrap').prepare_engine_imports(str(package / 'engine'))
        importlib.import_module('scripts.build_qgis_project')
        from qgis.core import QgsApplication, QgsProject
        from qgis.PyQt.QtCore import QProcess, QTimer
        from qgis.PyQt.QtGui import QFont, QFontDatabase
        from qgis.PyQt.QtWidgets import QDialog, QMessageBox, QWidget
        app = QgsApplication([], False); app.initQgis()
        for font in ('C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/segoeui.ttf'):
            QFontDatabase.addApplicationFont(font)
        app.setFont(QFont('Microsoft YaHei', 9))
        prefix = 'qgis_plugin.cad2gis_design.workbench'
        dialog_class = importlib.import_module(prefix + '.generic_project').GenericProjectDialog
        panel_class = importlib.import_module(prefix + '.multisource').MultisourceRoutingPanel
        def qt_error(kind, error, trace):
            callback_errors.append(''.join(traceback.format_exception(kind, error, trace)))
        sys.excepthook = qt_error
        # Close only messages from this isolated process. UI errors become
        # evidence instead of leaving a hidden modal box hanging the harness.
        def collect_messages():
            for widget in app.topLevelWidgets():
                if isinstance(widget, QMessageBox) and widget.isVisible():
                    messages.append({'title': widget.windowTitle(), 'text': widget.text()})
                    widget.done(QMessageBox.Ok)
        timer = QTimer(); timer.setInterval(100); timer.timeout.connect(collect_messages); timer.start()
        source = synthetic_request(out); write(out / 'synthetic-input.json', source)
        dialog = dialog_class(package, existing_manifest=source)
        dialog.resize(840, 700); dialog.show(); app.processEvents()
        dialog.grab().save(str(out / '01-real-project-dialog.png'))
        dialog.accept(); app.processEvents()
        assert dialog.result() == QDialog.Accepted, dialog.issues.toPlainText()
        assert dialog.created_project and dialog.created_project['status'] == 'READY', dialog.last_result
        report['import_result'] = dialog.created_project
        report['checks'].append('actual_dialog_and_importer_created_two_pm_project')
        owner = QWidget(); owner.resize(940, 920)
        panel = panel_class(owner, registry_path=out / 'isolated-project-registry.json')
        panel.register_project(dialog.manifest_path)
        panel.outdir.setText(str(out / 'jobs')); panel.accept.setChecked(True)
        panel.resize(920, 900); owner.show(); panel.show(); app.processEvents()
        panel.grab().save(str(out / '02-registered-project-panel.png'))
        assert panel.is_generic_project() and panel.current_project_id() == source['project_id']
        assert not panel._generic_blocking_issues, panel._generic_blocking_issues
        assert panel.surface_model.currentData() == 'IMPORTED'
        report['checks'].append('actual_panel_registered_arbitrary_project_using_isolated_registry')
        panel.run('ALL'); app.processEvents()
        assert panel.process is not None and panel.output is not None, messages or panel.detail.toPlainText()
        report['job_directory'] = str(panel.output); report['worker_pid'] = int(panel.process.processId())
        report['request'] = read(panel.output / 'request.json')
        assert report['request']['mode'] == 'ALL' and report['request']['surface_model'] == 'IMPORTED'
        report['checks'].append('actual_qprocess_started_without_solver_mocks')
        deadline = time.monotonic() + args.timeout_seconds; previous = None
        with (out / 'ui-worker-timeline.jsonl').open('w', encoding='utf-8') as timeline:
            while panel.process.state() != QProcess.NotRunning:
                app.processEvents()
                if callback_errors:
                    raise RuntimeError(callback_errors[-1])
                status_path = panel.output / 'run-status.json'
                if status_path.is_file():
                    try:
                        status = read(status_path)
                    except (OSError, ValueError):
                        status = {}
                    current = (status.get('status'), status.get('phase'), status.get('reason'))
                    if current != previous:
                        record = {'elapsed_seconds': round(time.monotonic() - started, 3), **status}
                        timeline.write(json.dumps(record, ensure_ascii=False) + '\n'); timeline.flush()
                        print(json.dumps(record, ensure_ascii=False), flush=True); previous = current
                if time.monotonic() > deadline:
                    raise TimeoutError('Native generic UI solve exceeded %s seconds' % args.timeout_seconds)
                time.sleep(.04)
        app.processEvents(); panel.refresh_state()
        state = read(panel.output / 'run-status.json')
        report['worker_exit_code'] = panel.process.exitCode(); report['final_state'] = state
        assert panel.process.exitCode() == 0 and state.get('status') == 'COMPLETE', state
        assert state.get('native_export_verified') is True, state
        report['checks'].append('real_multi_pm_solver_reached_complete_with_verified_native_exports')
        panel.grab().save(str(out / '03-completed-project-panel.png'))
        report['candidates'] = check_candidates(panel.output, source)
        report['checks'].append('both_native_candidates_reopened_utm48s_fixed_assets_demand_141_fields_two_pm')
        # Exercise task restoration against the job's own immutable source bundle.
        completed_job = panel.output
        panel.restore_source(completed_job)
        assert panel.current_project_id() == source['project_id'] and panel.surface_model.currentData() == 'IMPORTED'
        panel.output = completed_job; panel.refresh_state()
        report['checks'].append('completed_job_frozen_source_restored_generic_identity')
        assert not callback_errors and not messages, {'callbacks': callback_errors, 'messages': messages}
        report['status'] = 'PASS'
    except BaseException as error:
        report.update(status='FAIL', error=str(error), traceback=traceback.format_exc())
        print(report['traceback'], flush=True)
    finally:
        job = report.get('job_directory')
        report['diagnostics'] = failure_logs(job)
        report['ui_messages'] = messages; report['callback_errors'] = callback_errors
        if panel and app and report['status'] != 'PASS':
            panel.grab().save(str(out / 'failure-project-panel.png'))
        if panel and panel.process and panel.process.state() != QProcess.NotRunning:
            panel.cancel_job(); deadline = time.monotonic() + 25
            while panel.process.state() != QProcess.NotRunning and time.monotonic() < deadline:
                app.processEvents(); time.sleep(.05)
            if panel.process.state() != QProcess.NotRunning:
                pid = int(panel.process.processId())
                stopped = subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True,
                    text=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                report['forced_test_worker_cleanup'] = {'pid': pid, 'returncode': stopped.returncode,
                    'output': stopped.stdout + stopped.stderr}
        report['elapsed_seconds'] = round(time.monotonic() - started, 3)
        report['finished_utc'] = datetime.now(timezone.utc).isoformat()
        write(out / 'ui-e2e-report.json', report)
        print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
        if panel:
            panel.dispose(); panel.close()
        if dialog:
            dialog.close()
        if owner:
            owner.close()
        if app:
            QgsProject.instance().clear(); app.processEvents(); gc.collect(); app.exitQgis()
    return 0 if report['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())

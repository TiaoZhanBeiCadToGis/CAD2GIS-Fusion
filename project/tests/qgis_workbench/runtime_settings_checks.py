"""Real Qt/process regressions for stale settings and failed worker startup.

Run with an isolated QGIS profile and the installed FiberWeave dialog class.
No probe responses or subprocess launches are mocked.
"""
from pathlib import Path
import time


def run(output, dialog_class, iface, engine, python):
    from qgis.PyQt.QtCore import QProcess, QSettings
    from qgis.PyQt.QtTest import QTest
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    settings = QSettings()
    prefix = dialog_class.SETTINGS_PREFIX
    checks = []

    def wait_for(predicate):
        deadline = time.monotonic() + 30
        while not predicate():
            assert time.monotonic() < deadline, 'Native worker response timed out'
            QTest.qWait(50)

    def idle(dialog):
        return not any(p.state() != QProcess.NotRunning for p in dialog.findChildren(QProcess))

    missing = str(output / 'moved-old-plugin' / 'engine')
    settings.setValue(prefix + '/engine', missing)
    settings.setValue(prefix + '/python', python)
    settings.setValue(prefix + '/output', str(output / 'chosen-output'))
    settings.sync()
    dialog = dialog_class(iface)
    dialog.show()
    wait_for(lambda: hasattr(dialog, '_model_installations') and idle(dialog))
    assert Path(dialog.engine_edit.text()).resolve() == Path(engine).resolve()
    assert QSettings().value(prefix + '/engine') == str(Path(engine).resolve())
    assert dialog.output_edit.text() == str(output / 'chosen-output')
    checks.extend(['stale-settings-recovered', 'recovery-persisted', 'output-preserved', 'real-model-probe'])
    dialog.close()
    dialog.deleteLater()
    QTest.qWait(50)

    dialog = dialog_class(iface)
    dialog.show()
    wait_for(lambda: hasattr(dialog, '_model_installations') and idle(dialog))
    assert Path(dialog.engine_edit.text()).resolve() == Path(engine).resolve()
    checks.append('reopen-uses-repaired-settings')
    from importlib import import_module
    demo = import_module(dialog_class.__module__.rsplit('.', 1)[0] + '.demo_data').ensure_demo_dxf(output / 'demo')
    dialog.engine_edit.setText(missing)
    dialog._refresh_models()
    wait_for(lambda: '模型检测失败' in dialog.llm_status.text())
    assert dialog.engine_edit.text() == missing
    checks.extend(['explicit-invalid-engine-reported', 'explicit-engine-not-silently-replaced'])
    dialog.input_edit.setText(str(demo))
    dialog._inspect_input()
    wait_for(lambda: '不存在或不完整' in dialog.crs_note.text())
    assert not dialog.run_button.isEnabled()
    checks.append('invalid-engine-inspection-disabled')
    dialog._api_probe('test')
    wait_for(lambda: dialog.api_test_button.isEnabled())
    assert dialog.api_list_button.isEnabled() and '不存在或不完整' in dialog.api_status.text()
    checks.append('invalid-engine-api-retry-enabled')

    dialog.engine_edit.setText(str(engine))
    dialog.python_edit.setText(str(output / 'missing-python.exe'))
    dialog._refresh_models()
    wait_for(lambda: '无法启动 Worker Python' in dialog.llm_status.text())
    checks.append('failed-python-model-probe-reported')
    dialog._inspect_input()
    wait_for(lambda: '无法启动 Worker Python' in dialog.crs_note.text())
    assert not dialog.run_button.isEnabled()
    checks.append('failed-python-inspection-disabled')
    dialog._api_probe('test')
    wait_for(lambda: dialog.api_test_button.isEnabled())
    assert dialog.api_list_button.isEnabled() and '无法启动 Worker Python' in dialog.api_status.text()
    checks.append('failed-python-api-retry-enabled')

    dialog.python_edit.setText(python)
    del dialog._model_installations
    dialog._refresh_models()
    wait_for(lambda: hasattr(dialog, '_model_installations') and idle(dialog))
    assert '模型检测失败' not in dialog.llm_status.text()
    checks.append('model-retry-after-repair')
    dialog._inspect_input()
    wait_for(lambda: dialog.run_button.isEnabled())
    assert dialog._inspected_path == str(demo)
    checks.append('real-dxf-inspection-after-repair')
    settings.setValue(prefix + '/demo_dir', str(output / 'demo-button'))
    settings.sync()
    dialog._load_demo()
    wait_for(lambda: dialog.run_button.isEnabled())
    assert dialog._inspected_path == dialog.input_edit.text()
    checks.append('demo-button-starts-real-inspection')
    dialog._refresh_models()
    dialog.close()
    QTest.qWait(100)
    assert idle(dialog)
    checks.append('close-stops-running-probes')
    dialog.deleteLater()
    return {'status': 'PASS', 'checks': checks}

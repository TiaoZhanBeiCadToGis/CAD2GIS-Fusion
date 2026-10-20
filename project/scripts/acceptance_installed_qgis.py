"""Drive the normally installed plugin in a fresh QGIS profile; no source loading.

FIBERWEAVE_ACCEPTANCE_OUTPUT / INPUT / CHECKS point to the evidence directory,
real CAD drawing and tests/qgis_workbench/live_checks.py respectively.
The QGIS plugin must already be installed and enabled in this profile.
"""
import importlib.util
import json
import os
from pathlib import Path
import sys
import time
import traceback

from qgis.core import Qgis, QgsProject
from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtGui import QFont
from qgis.PyQt.QtWidgets import QApplication
from qgis.utils import iface, plugins

output = Path(os.environ['FIBERWEAVE_ACCEPTANCE_OUTPUT'])
output.mkdir(parents=True, exist_ok=True)
errors = []
report = {'status': 'RUNNING', 'qgis': Qgis.QGIS_VERSION, 'host': 'qgis-ltr-bin.exe', 'checks': []}
started = time.monotonic()


def save():
    (output/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')


def exception(kind, value, tb):
    errors.append(''.join(traceback.format_exception(kind, value, tb)))
    (output/'qgis-errors.log').write_text('\n'.join(errors), encoding='utf-8')


sys.excepthook = exception


def begin():
    try:
        assert not QgsProject.instance().mapLayers()
        if 'tracenet_cad2gis' not in plugins:
            from qgis.utils import loadPlugin, startPlugin
            from qgis.core import QgsSettings
            assert loadPlugin('tracenet_cad2gis'), 'QGIS could not load the installed plugin'
            assert startPlugin('tracenet_cad2gis'), 'QGIS could not activate the installed plugin'
            QgsSettings().setValue('PythonPlugins/tracenet_cad2gis', True)
        assert 'tracenet_cad2gis' in plugins, 'Installed plugin was not registered by QGIS plugin manager'
        import tracenet_cad2gis
        report['plugin_path'] = str(Path(tracenet_cad2gis.__file__).parent)
        assert '/python/plugins/' in report['plugin_path'].replace('\\', '/')
        plugin = plugins['tracenet_cad2gis']
        spec = importlib.util.spec_from_file_location('fw_live_checks', os.environ['FIBERWEAVE_ACCEPTANCE_CHECKS'])
        checks = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checks)
        QApplication.setFont(QFont('Microsoft YaHei', 10))
        iface.mainWindow().resize(1500, 960)
        wb = checks.check_empty(plugin, iface)
        assert Path(sys.modules[type(wb).__module__].__file__).is_relative_to(Path(report['plugin_path']))
        iface.mainWindow().grab().save(str(output/'01-no-project-disabled.png'))
        wb.actions['convert'].trigger()
        dialog = plugin.dialog
        dialog.input_edit.setText(os.environ['FIBERWEAVE_ACCEPTANCE_INPUT'])
        dialog.output_edit.setText(str(output/'delivery'))
        dialog.profile_edit.clear()
        dialog.source_epsg.clear()
        dialog.target_epsg.clear()
        dialog.engine_edit.setText(str(Path(report['plugin_path'])/'engine'))
        dialog.basemap_combo.setCurrentIndex(dialog.basemap_combo.findData('off'))
        dialog.format_combo.setCurrentIndex(dialog.format_combo.findData('gpkg'))
        dialog.load_check.setChecked(True)
        dialog.llm_check.setChecked(False)
        dialog._run()
        assert dialog.task is not None
        assert wb.busy and not wb.actions['select'].isEnabled()
        dialog.hide()
        iface.mainWindow().grab().save(str(output/'01b-converting-disabled.png'))
        report['worker_started'] = True
        save()
        def poll():
            try:
                if dialog.task is not None:
                    if time.monotonic()-started > 600:
                        raise RuntimeError('Conversion timed out')
                    QTimer.singleShot(600, poll)
                    return
                assert dialog.last_result is not None, dialog.log.toPlainText()
                assert dialog.last_presentation is not None, dialog.log.toPlainText()
                assert dialog.last_presentation['opened']
                (output/'conversion-result.json').write_text(json.dumps(dialog.last_result, ensure_ascii=False, indent=2), encoding='utf-8')
                report['checks'] = checks.check_delivery(plugin, iface, dialog.last_presentation['qgz'], output)
                report['checks'].append('actual DWG conversion through installed dialog, QgsTask, worker and presenter')
                report['objects'] = len(wb.records)
                report['issues'] = len(wb.delivery['issues'])
                report['project'] = dialog.last_presentation['qgz']
                assert not errors, '\n'.join(errors)
                report['status'] = 'PASS'
                report['seconds'] = round(time.monotonic()-started, 2)
                save()
                iface.mainWindow().setWindowTitle('FiberWeave · 已安装插件 · 真实转换与地图闭环')
                QTimer.singleShot(700, lambda: iface.mainWindow().grab().save(str(output/'05-installed-live.png')))
            except Exception:
                report.update(status='FAIL', error=traceback.format_exc())
                save()
        QTimer.singleShot(700, poll)
    except Exception:
        report.update(status='FAIL', error=traceback.format_exc())
        save()


save()
QTimer.singleShot(2000, begin)

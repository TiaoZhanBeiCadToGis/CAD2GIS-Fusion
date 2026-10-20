"""Load Q1 inside qgis-ltr-bin.exe via --code; keep the real host open afterward.

Use start_q1_qgis.ps1. This runner is for a fresh isolated profile/project only.
It never installs a plugin into the user's default QGIS profile.
"""
import json
import os
from pathlib import Path
import sys
import traceback

from qgis.core import Qgis, QgsCoordinateReferenceSystem, QgsProject
from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtGui import QColor, QFont
from qgis.PyQt.QtWidgets import QApplication
from qgis.utils import iface


root = Path(os.environ['FIBERWEAVE_Q1_ROOT']).resolve()
output = Path(os.environ['FIBERWEAVE_Q1_OUTPUT']).resolve()
sys.path.insert(0, str(root / 'project'))
output.mkdir(parents=True, exist_ok=True)
callback_errors = []


def report_exception(kind, value, tb):
    message = ''.join(traceback.format_exception(kind, value, tb))
    callback_errors.append(message)
    with (output / 'qgis-errors.log').open('a', encoding='utf-8') as stream:
        stream.write(message)


sys.excepthook = report_exception


def start():
    report = {'status': 'RUNNING', 'qgis': Qgis.QGIS_VERSION,
              'sample_kind': 'SYNTHETIC_TEST', 'provider': 'MOCK_ONLY',
              'host': 'qgis-ltr-bin.exe', 'checks': [], 'output': str(output)}
    (output / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    try:
        # The PowerShell launcher always supplies a new isolated profile.
        if QgsProject.instance().mapLayers() or QgsProject.instance().fileName():
            raise RuntimeError('Q1 演示要求空白独立工程，拒绝覆盖已有工程。')
        QApplication.setFont(QFont('Microsoft YaHei', 10))
        iface.mainWindow().setWindowTitle(f'FiberWeave Q1 · {output.name} · SYNTHETIC_TEST')
        iface.mainWindow().resize(1500, 940)
        QgsProject.instance().setCrs(QgsCoordinateReferenceSystem('EPSG:32631'))
        iface.mapCanvas().setCanvasColor(QColor('#f7fafb'))
        from qgis_plugin.cad2gis_design.workbench.registration import register
        if os.environ.get('FIBERWEAVE_Q1_AUTOTEST') == '1':
            from tests.qgis_workbench.native_checks import run
            dock, checks = run(iface, output)
            registration = register(iface, dock)
            report['checks'] = checks
            # Exercise the same registration/reopen lifecycle the owner integrates.
            assert register(iface) is registration
            registration.dispose()
            assert getattr(iface, 'fiberweave_q1', None) is None
            registration = register(iface)
            registration.show()
            report['checks'].append('registration is idempotent; dispose and reopen succeed')
        else:
            registration = register(iface)
            registration.show()
        if callback_errors:
            raise RuntimeError('\n'.join(callback_errors))
        iface.mainWindow().setWindowTitle(f'FiberWeave Q1 · {output.name} · SYNTHETIC_TEST')
        report['status'] = 'PASS' if os.environ.get('FIBERWEAVE_Q1_AUTOTEST') == '1' else 'READY'
        report['publication_status'] = 'NOT_PUBLISHED'
        report['interaction'] = 'Qt mouse/keyboard events in the native QGIS application'
        iface.messageBar().pushSuccess('FiberWeave Q1', '只读地图工作台已就绪；合成演示，不是正式工程成果。')
        QTimer.singleShot(700, lambda: iface.mainWindow().grab().save(str(output / 'q1-live.png')))
    except Exception:
        report['status'] = 'FAIL'
        report['error'] = traceback.format_exc()
        iface.messageBar().pushCritical('FiberWeave Q1', '验证失败，详见 report.json。')
    (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')


QTimer.singleShot(1600, start)

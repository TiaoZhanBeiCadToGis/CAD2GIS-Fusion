"""QGIS --code acceptance driver for the packaged local review entry point."""
from pathlib import Path
import json
import os
import time
import traceback
from urllib.request import urlopen

from qgis.core import QgsProject
from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import QApplication
import qgis.utils

OUT=Path(os.environ['FW_HANDOVER_NATIVE_OUTPUT'])
OUT.mkdir(parents=True,exist_ok=True)
DELIVERY=Path(os.environ['FW_HANDOVER_NATIVE_DELIVERY'])
started=time.monotonic()
opened=[]
original_open=QDesktopServices.openUrl
session=None


def finish(passed,detail):
    QDesktopServices.openUrl=original_open
    (OUT/'native.json').write_text(json.dumps(dict(passed=passed,detail=detail),ensure_ascii=False,indent=2),encoding='utf8')
    if session and session.process.poll() is None:
        session.process.terminate()
    QgsProject.instance().setDirty(False)
    QgsProject.instance().clear()
    if 'fiberweave' in qgis.utils.plugins:
        qgis.utils.unloadPlugin('fiberweave')
    QTimer.singleShot(300,QApplication.instance().quit)


def poll():
    try:
        if time.monotonic()-started>120:
            raise RuntimeError('Review session startup timed out: '+session.log.read_text(encoding='utf8'))
        if session.process.poll() is not None:
            raise RuntimeError(session.log.read_text(encoding='utf8'))
        if not opened:
            QTimer.singleShot(300,poll)
            return
        base=opened[-1].removesuffix('/ui')
        with urlopen(base+'/handover',timeout=20) as response:
            flow=json.load(response)
        with urlopen(base+'/business',timeout=20) as response:
            business=json.load(response)
        assert len(QgsProject.instance().mapLayers())==8
        assert all(layer.isValid() for layer in QgsProject.instance().mapLayers().values())
        assert flow['selected']['kind']=='package' and business['features']
        qgis.utils.iface.mainWindow().grab().save(str(OUT/'qgis.png'))
        finish(True,dict(menu_entry=True,local_service=True,source_sha256=flow['source_sha256'],
            business_count=len(business['features']),qgis_layers=8,plugin=plugin.__file__ if hasattr(plugin,'__file__') else type(plugin).__module__,
            worker_python=session.process.args[0],browser_url=opened[-1]))
    except Exception:
        finish(False,traceback.format_exc())


def start():
    global session,plugin
    try:
        assert qgis.utils.loadPlugin('fiberweave')
        assert qgis.utils.startPlugin('fiberweave')
        plugin=qgis.utils.plugins['fiberweave']
        assert QgsProject.instance().read(str(DELIVERY/'FiberWeave.qgz'))
        QDesktopServices.openUrl=lambda url: opened.append(url.toString()) or True
        plugin.handover_action.trigger()
        session=next(iter(plugin._handover_sessions.values()))
        poll()
    except Exception:
        finish(False,traceback.format_exc())


QTimer.singleShot(1200,start)

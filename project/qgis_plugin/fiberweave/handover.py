"""Open a source-bound review session from a local QGIS delivery."""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import time
from uuid import uuid4

from qgis.PyQt.QtCore import QStandardPaths, QTimer, QUrl
from qgis.PyQt.QtGui import QDesktopServices


class HandoverSession:
    def __init__(self, iface, delivery, engine, python):
        self.iface = iface
        self.delivery = Path(delivery).resolve()
        key = hashlib.sha256(str(self.delivery).encode()).hexdigest()[:24]
        cache = Path(QStandardPaths.writableLocation(QStandardPaths.CacheLocation)) / 'FiberWeave' / key
        cache.mkdir(parents=True, exist_ok=True)
        self.ready = cache / (uuid4().hex + '.json')
        self.log = self.ready.with_suffix('.log')
        self.url = None
        self.started = time.monotonic()
        environment = os.environ.copy()
        environment['PYTHONPATH'] = os.pathsep.join([str(Path(engine)/'vendor'), str(engine), environment.get('PYTHONPATH','')])
        environment['PYTHONIOENCODING'] = 'utf-8'
        with self.log.open('w', encoding='utf8') as output:
            self.process = subprocess.Popen([str(python), '-m', 'services.review_session',
                '--delivery', str(self.delivery), '--workspace', str(cache), '--ready', str(self.ready)],
                cwd=str(engine), env=environment, stdout=output, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        self.timer = QTimer(iface.mainWindow())
        self.timer.timeout.connect(self.poll)
        self.timer.start(300)

    def poll(self):
        if self.ready.is_file():
            try:
                receipt = json.loads(self.ready.read_text(encoding='utf8'))
                if receipt['delivery'] != str(self.delivery):
                    raise ValueError('Review session belongs to another delivery')
                self.url = receipt['url']
                self.timer.stop()
                QDesktopServices.openUrl(QUrl(self.url))
            except (ValueError, KeyError):
                self.timer.stop()
                self.iface.messageBar().pushWarning('交付版本', '启动回执不匹配，请重新打开工作台。')
        elif self.process.poll() is not None or time.monotonic()-self.started > 60:
            self.timer.stop()
            self.iface.messageBar().pushWarning('交付版本', f'工作台未能启动，请查看 {self.log}')

    def open(self):
        if self.process.poll() is not None:
            return False
        if self.url:
            QDesktopServices.openUrl(QUrl(self.url))
        return True

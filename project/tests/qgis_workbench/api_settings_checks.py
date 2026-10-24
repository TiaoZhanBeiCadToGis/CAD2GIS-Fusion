"""Native API settings state/lifecycle checks; no external network or real key."""
import json
from pathlib import Path
import threading


def run(output):
    from qgis.PyQt.QtCore import QThread
    from qgis.PyQt.QtTest import QTest
    from qgis.PyQt.QtWidgets import QApplication, QLineEdit
    from cad2gis.agent.client import ChatSettings
    from qgis_plugin.cad2gis_design.workbench.agent_chat import AgentSettingsDialog

    class Client:
        gate = None
        error = False
        empty = False

        def __init__(self, settings):
            self.settings = settings

        def complete(self, messages, tools):
            assert QThread.currentThread() != QApplication.instance().thread()
            assert len(messages) == 1 and 'connection test' in messages[0]['content']
            assert not tools and not self.settings.vision and not self.settings.tools_enabled
            if self.gate:
                self.gate.wait(2)
            if self.error:
                raise ValueError('Rejected token ' + self.settings.api_key)
            return {'role': 'assistant', 'content': '' if self.empty else 'OK'}

    def wait(dialog):
        for _ in range(150):
            QTest.qWait(20)
            if dialog._test_worker is None:
                return
        raise AssertionError('Connection test did not complete')

    settings = ChatSettings(api_key='sk-fake-native-test-only')
    dialog = AgentSettingsDialog(settings, client_factory=Client)
    dialog.show()
    assert dialog.key_input.echoMode() == QLineEdit.Password
    dialog.test_button.click()
    assert not dialog.test_button.isEnabled()
    wait(dialog)
    assert dialog.connection_verified and '测试通过' in dialog.error_label.text()
    dialog.model_input.setCurrentText('changed-model')
    assert not dialog.connection_verified and '尚未验证' in dialog.error_label.text()
    Client.error = True
    dialog.test_button.click()
    wait(dialog)
    assert not dialog.connection_verified and '连接失败' in dialog.error_label.text()
    assert settings.api_key not in dialog.error_label.text()
    Client.error, Client.empty = False, True
    dialog.test_button.click()
    wait(dialog)
    assert not dialog.connection_verified and '空文字' in dialog.error_label.text()
    Client.empty, Client.gate = False, threading.Event()
    dialog.test_button.click()
    dialog.url_input.setText('https://example.com/v1')
    assert not dialog.key_input.text()
    Client.gate.set()
    wait(dialog)
    assert not dialog.connection_verified
    assert '尚未验证' in dialog.error_label.text()
    dialog.key_input.setText('sk-fake-native-test-only')
    Client.gate = threading.Event()
    dialog.test_button.click()
    dialog.reject()
    Client.gate.set()
    wait(dialog)
    assert not dialog.connection_verified
    assert dialog._test_settings is None
    dialog.deleteLater()
    QTest.qWait(50)
    result = {'status': 'PASSED', 'checks': ['background-text-only-request',
        'masked-key', 'success-only-after-response', 'edit-invalidates-verification',
        'failure-redaction', 'empty-response-unverified', 'endpoint-clears-key',
        'stale-response-ignored', 'close-in-flight-safe']}
    Path(output).mkdir(parents=True, exist_ok=True)
    (Path(output) / 'api-settings-checks.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    return result


if __name__ == '__main__':
    import os
    import sys
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    root = Path(__file__).resolve().parents[3]
    sys.path.insert(0, str(root / 'project'))
    from qgis.core import QgsApplication
    app = QgsApplication([], True)
    app.initQgis()
    try:
        print(json.dumps(run(root / 'outputs/ui-20261024/plugin-violet'), ensure_ascii=False))
    finally:
        app.exitQgis()

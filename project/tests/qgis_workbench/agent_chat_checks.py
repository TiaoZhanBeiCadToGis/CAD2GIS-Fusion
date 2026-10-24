"""Native Qt thread/lifecycle and human-approval checks, no remote credentials."""
import importlib.util
import json
from pathlib import Path
import threading


def run(output):
    assert importlib.util.find_spec('qgis_plugin.cad2gis_design.workbench.agent_chat'), 'Agent chat not implemented'
    from qgis.PyQt.QtCore import QThread, Qt, pyqtSignal
    from qgis.PyQt.QtTest import QTest
    from qgis.PyQt.QtWidgets import QApplication, QWidget
    from qgis.core import QgsProject
    from cad2gis.agent.client import ChatSettings
    from qgis_plugin.cad2gis_design.workbench.agent_chat import AgentChat, AgentSettingsDialog
    from qgis_plugin.cad2gis_design.workbench.agent_chat import _request_history
    old_receipt = json.dumps({'count': 682, 'result_id': 'old-result', 'features': [
        {'id': str(i), 'geometry': 'x' * 1000} for i in range(10)]})
    original = [{'role':'user','content':'create'}, {'role':'tool','content':old_receipt},
                {'role':'assistant','content':'Created result'}, {'role':'user','content':'follow-up'},
                {'role':'tool','content':old_receipt}, {'role':'user','content':'remove it'}]
    compact = _request_history(original)
    preserved = json.loads(compact[1]['content'])
    assert preserved['count']==682 and preserved['result_id']=='old-result' and preserved['history_summary']
    assert compact[4]['content']==old_receipt and original[1]['content']==old_receipt

    class Workbench(QWidget):
        selectionContextChanged = pyqtSignal(dict)
        def __init__(self):
            super().__init__()
            self.project = QgsProject.instance()
    class Bridge:
        def __init__(self):
            self.token, self.calls, self.approved, self.disposed = 'one', [], [], False
        def schemas(self):
            return [{'type': 'function', 'function': {'name': 'prepare_move', 'parameters': {'type': 'object'}}}]
        def execute(self, name, args):
            assert QThread.currentThread() == app.thread(), 'QGIS bridge must run on main thread'
            if name == 'get_context':
                return {'ok': True, 'context_token': self.token}
            self.calls.append((name, args))
            if name == 'prepare_move':
                return {'ok': True, 'requires_approval': True, 'proposal_id': 'proposal-1', 'preview': {'dx_m': 5}}
            if name == 'cancel_edit_proposals':
                return {'ok': True, 'cancelled_count': 1}
            if name == 'length_evidence':
                return {'ok':True, 'paper_length_m':157, 'geodesic_m':156.67, 'source_geometry_length':157.677}
            return {'ok': False, 'error': 'unknown tool'}
        def approve(self, proposal_id):
            assert QThread.currentThread() == app.thread()
            self.approved.append(proposal_id)
            return {'ok': True, 'undo_id': 'undo-1'}
        def cancel_proposals(self):
            pass
        def dispose(self):
            self.disposed = True
    class Client:
        responses, histories, gate = [], [], None
        def __init__(self, settings):
            pass
        def complete(self, messages, tools):
            assert QThread.currentThread() != app.thread(), 'network must run off main thread'
            Client.histories.append(messages)
            if Client.gate:
                Client.gate.wait(2)
            return Client.responses.pop(0)
    def call(name, args='{}'):
        return {'role': 'assistant', 'content': '<b>预览</b>', 'tool_calls': [
            {'id': 'c1', 'type': 'function', 'function': {'name': name, 'arguments': args}}]}
    def wait_idle(chat):
        for _ in range(200):
            QTest.qWait(10)
            if not chat._busy:
                return
        raise AssertionError('Agent did not finish')
    app = QApplication.instance()
    workbench, bridge = Workbench(), Bridge()
    settings = ChatSettings(api_key='test-session-key')
    chat = AgentChat(workbench, bridge=bridge, settings=settings, client_factory=Client)
    chat.resize(760, 700)
    chat.show()
    assert all(hasattr(chat, name) for name in ('send_button', 'stop_button', 'new_button',
        'settings_button', 'attach_button', 'apply_button', 'transcript', 'input', 'status_label'))
    assert chat.proposal_box.isHidden() and chat.details.isHidden()
    # A normal conversation keeps both sides and supports the expected shortcuts.
    Client.responses = [{'role': 'assistant', 'content': '**你好**，有什么想聊的？'}]
    chat.input.setPlainText('你好')
    QTest.keyClick(chat.input, Qt.Key_Return, Qt.ShiftModifier)
    assert '\n' in chat.input.toPlainText() and not chat._busy
    QTest.keyClick(chat.input, Qt.Key_Return)
    wait_idle(chat)
    assert '有什么想聊的' in chat.transcript.toPlainText() and '**你好**' not in chat.transcript.toPlainText()
    Client.responses = [{'role': 'assistant', 'content': '2。'}]
    chat.input.setPlainText('1+1等于几？')
    QTest.keyClick(chat.input, Qt.Key_Return)
    wait_idle(chat)
    assert [m['content'] for m in Client.histories[-1] if m['role'] == 'user'] == ['你好', '1+1等于几？']
    assert '你好' in chat.transcript.toPlainText() and '1+1' in chat.transcript.toPlainText() and '2。' in chat.transcript.toPlainText()
    assert not bridge.calls, 'ordinary conversation does not require an engineering tool'
    Client.responses = [call('length_evidence'),
        {'role':'assistant','content':'各口径最大差0.33米'},
        {'role':'assistant','content':'纸面标签比测地长度长0.33米，其他口径另行比较；无容差不能判合格。'}]
    chat.input.setPlainText('核对长度');chat.send();wait_idle(chat)
    assert '各口径最大差0.33米' not in chat.transcript.toPlainText()
    assert '纸面标签比测地长度长' in chat.transcript.toPlainText()
    assert '草稿JSON字符串' in Client.histories[-1][-1]['content']
    bridge.current_review_summary=lambda: {'review_state':'CURRENT', 'rule_status_counts':{'PASS':7,'FAIL':2},
        'blocking_rule_count':2,'blocking_finding_count':4}
    Client.responses=[{'role':'assistant','content':'9条PASS，只剩1个阻断规则。'},
                      {'role':'assistant','content':'当前7条PASS，2个阻断规则，4条阻断发现。'}]
    chat.input.setPlainText('撤销之后还有哪些阻断？');chat.send();wait_idle(chat)
    assert '9条PASS，只剩1个阻断规则' not in chat.transcript.toPlainText()
    assert '当前7条PASS，2个阻断规则' in chat.transcript.toPlainText()
    assert any('blocking_rule_count' in m.get('content','') for m in Client.histories[-1] if m['role']=='system')
    del bridge.current_review_summary
    chat.new_chat()
    Client.responses = [call('prepare_move'), {'role': 'assistant', 'content': '等待人工批准'}]
    chat.input.setPlainText('向东移动5米')
    chat.send_button.click()
    wait_idle(chat)
    assert bridge.approved == [] and chat.apply_button.isEnabled(), chat.transcript.toPlainText() + chat.tool_log.toPlainText()
    assert '<b>预览</b>' in chat.transcript.toPlainText(), 'model text must remain literal'
    assert Client.histories[-1][-1]['role'] == 'tool'
    assert Client.histories[-1][-2]['tool_calls'][0]['id'] == 'c1'
    assert 'requires_approval' in Client.histories[-1][-1]['content']
    assert 'requires_approval' not in chat.transcript.toPlainText(), 'raw tools belong in expandable details'
    assert 'requires_approval' in chat.tool_log.toPlainText()
    assert not chat.proposal_box.isHidden()
    Client.responses = [{'role': 'assistant', 'content': '只会改变预览中的工作副本，尚未应用。'}]
    chat.input.setPlainText('这个方案会影响原图吗？')
    chat.send()
    wait_idle(chat)
    assert chat._pending and chat.apply_button.isEnabled(), 'a follow-up must keep the reviewable proposal'
    assert chat._pending[0]['token'] == chat._token
    # Explicit cancellation is visible to the model as well as the button state.
    chat.cancel_proposals()
    assert not chat.apply_button.isEnabled()
    assert '取消' in chat.messages[-1]['content']
    Client.responses = [call('prepare_move'), {'role': 'assistant', 'content': '等待人工批准'}]
    chat.input.setPlainText('重新预览')
    chat.send()
    wait_idle(chat)
    Client.responses = [{'role': 'assistant', 'content': '已经应用，可撤销'}]
    chat.apply_button.click()
    wait_idle(chat)
    assert bridge.approved == ['proposal-1']
    assert 'undo-1' in chat.transcript.toPlainText()
    Client.responses = [call('prepare_move'), {'role':'assistant','content':'等待批准'}]
    chat.input.setPlainText('预览另一次移动');chat.send();wait_idle(chat)
    Client.responses = [call('cancel_edit_proposals'), {'role':'assistant','content':'已取消'}]
    chat.input.setPlainText('取消方案');chat.send();wait_idle(chat)
    assert not chat._pending and chat.proposal_box.isHidden()
    # Invalid tool arguments are returned to the model, not silently discarded.
    Client.responses = [call('prepare_move', 'not-json'), {'role': 'assistant', 'content': '参数失败'}]
    chat.input.setPlainText('坏参数')
    chat.send()
    wait_idle(chat)
    assert json.loads(Client.histories[-1][-1]['content'])['ok'] is False
    # Cancelling and starting a new chat must discard a late model tool call.
    Client.gate = threading.Event()
    Client.responses = [call('prepare_move')]
    chat.input.setPlainText('取消测试')
    chat.send()
    QTest.qWait(30)
    before = len(bridge.calls)
    chat.stop()
    chat.new_chat()
    assert chat._client is None, 'new chat must release completed client/history copies'
    Client.gate.set()
    QTest.qWait(100)
    assert len(bridge.calls) == before and not chat._pending
    # Project/selection mutation while waiting also rejects late tool execution.
    Client.gate = threading.Event()
    Client.responses = [call('prepare_move')]
    chat.input.setPlainText('陈旧请求')
    chat.send()
    QTest.qWait(30)
    bridge.token = 'two'
    Client.gate.set()
    wait_idle(chat)
    assert len(bridge.calls) == before
    assert '变化' in chat.transcript.toPlainText()
    Client.gate = None
    # Tool loops are bounded and preserve a receipt for every assistant call.
    Client.responses = [call('read_unknown') for _ in range(20)]
    chat.input.setPlainText('循环上限')
    chat.send()
    wait_idle(chat)
    assert chat._rounds == 12
    assert '12' in chat.transcript.toPlainText()
    QTest.qWait(30)
    assert not chat._workers, 'finished requests must release full image/history/key copies'
    chat.new_chat()
    many = [dict(call('read_unknown')['tool_calls'][0], id='c%d' % index) for index in range(30)]
    Client.responses = [{'role': 'assistant', 'content': None, 'tool_calls': many},
        {'role': 'assistant', 'content': None, 'tool_calls': many}]
    before = len(bridge.calls)
    chat.input.setPlainText('工具次数上限')
    chat.send()
    wait_idle(chat)
    assert len(bridge.calls) - before == 48
    assert len([m for m in chat.messages if m['role'] == 'tool']) == 60
    assert '48' in chat.status_label.text()
    # Session key may be edited but is never part of persisted safe settings.
    dialog = AgentSettingsDialog(settings, chat)
    assert dialog.key_input.echoMode() != 0
    assert 'api_key' not in settings.safe_values()
    dialog.env_input.setText('DEEPSEEK_API_KEY')
    dialog.provider_input.setCurrentIndex(dialog.provider_input.findData('qwen'))
    assert not dialog.key_input.text() and not dialog.env_input.text(), 'provider switch must clear credentials'
    dialog.key_input.setText('test-session-key')
    dialog.env_input.setText('DEEPSEEK_API_KEY')
    dialog.url_input.setText('https://example.com/v1')
    assert not dialog.key_input.text() and not dialog.env_input.text(), 'endpoint switch must clear credentials'
    assert hasattr(dialog, 'load_key_button'), 'explicit session-only local DeepSeek key loader is required'
    assert not dialog.load_key_button.isEnabled(), 'never load DeepSeek credentials for another host'
    from qgis_plugin.cad2gis_design.workbench import agent_chat as chat_module
    original_loader = chat_module.load_deepseek_session_key
    chat_module.load_deepseek_session_key = lambda: 'sk-explicit-session-test'
    try:
        dialog.provider_input.setCurrentIndex(dialog.provider_input.findData('custom'))
        dialog.url_input.setText('https://api.deepseek.com/v1')
        assert dialog.load_key_button.isEnabled()
        assert not dialog.key_input.text(), 'loading credentials must require an explicit button click'
        dialog.load_key_button.click()
        assert dialog.key_input.text() == 'sk-explicit-session-test'
        assert dialog.provider_input.currentData() == 'deepseek'
        assert '仅本次会话' in dialog.key_source_label.text()
        assert 'sk-explicit' not in dialog.key_source_label.text()
        dialog.model_input.setCurrentText('qwen-vl-ocr')
        assert not dialog.tools_input.isChecked() and dialog.vision_input.isChecked()
    finally:
        chat_module.load_deepseek_session_key = original_loader
    Path(output).mkdir(parents=True, exist_ok=True)
    assert chat.grab().save(str(Path(output) / 'agent-chat-native.png'))
    # Destroying the UI with a request in flight does not destroy a running QThread.
    Client.gate = threading.Event()
    Client.responses = [{'role': 'assistant', 'content': 'late'}]
    chat.input.setPlainText('退出测试')
    chat.send()
    QTest.qWait(30)
    chat.dispose()
    assert bridge.disposed
    chat.deleteLater()
    QTest.qWait(20)
    Client.gate.set()
    QTest.qWait(100)
    # The installed workbench must expose Agent even before a delivery is loaded.
    from qgis.PyQt.QtWidgets import QMainWindow
    from qgis.gui import QgsMapCanvas
    from qgis_plugin.cad2gis_design.workbench.live import DeliveryWorkbench
    class Iface:
        def __init__(self):
            self.window = QMainWindow()
            self.canvas = QgsMapCanvas(self.window)
            self.window.setCentralWidget(self.canvas)
        def mainWindow(self):
            return self.window
        def mapCanvas(self):
            return self.canvas
        def addDockWidget(self, area, dock):
            self.window.addDockWidget(area, dock)
        def removeDockWidget(self, dock):
            self.window.removeDockWidget(dock)
    iface = Iface()
    dock = DeliveryWorkbench(iface, lambda: None)
    assert 'agent' in dock.actions, 'Agent toolbar entry must be installed'
    assert dock.tabs.indexOf(dock.agent) >= 0
    dock.actions['agent'].trigger()
    assert dock.tabs.currentWidget() is dock.agent
    assert dock.actions['agent'].isEnabled(), 'Agent must inspect any current QGIS project'
    assert dock.status.isHidden(), 'delivery banner must not displace the conversation'
    assert dock.titleBarWidget() is not None and dock.title_label.wordWrap()
    dock.dispose()
    QTest.qWait(20)
    return {'status': 'PASSED', 'checks': ['native-controls', 'background-network',
        'main-thread-tools', 'tool-history', 'human-approval', 'malformed-arguments',
        'literal-model-text', 'cancel-late-response', 'stale-context', 'dispose-running-thread',
        'live-workbench-entry', 'round-limit', 'tool-call-limit', 'finished-worker-release',
        'provider-credential-reset', 'explicit-official-key-loader', 'ocr-without-tools',
        'keyboard-send-newline', 'multi-turn-conversation', 'markdown-answers',
        'collapsed-tool-receipts', 'contextual-approval-controls', 'adaptive-dock-title',
        'proposal-survives-followup', 'natural-language-proposal-cancellation', 'bounded-older-tool-history',
        'evidence-answer-consistency-review','cached-review-claims-use-current-state']}


if __name__ == '__main__':
    import os
    import sys
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from qgis.core import QgsApplication
    app = QgsApplication([], False)
    app.initQgis()
    destination = Path(__file__).resolve().parents[2] / 'data/temp/qgis-agent-20261021/chat'
    try:
        result = run(destination)
        print(json.dumps(result, ensure_ascii=False))
        (destination / 'native-chat-result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    finally:
        app.exitQgis()

"""Controlled subprocess boundary for lifecycle tests; never used by the server."""
import json
import subprocess
import sys
import time
from pathlib import Path

packet = json.loads(sys.stdin.readline())
request = packet['request']
mode = request.get('mode', 'success')
if mode == 'unicode':
    print(json.dumps({'type': 'progress', 'message': '中文进度'}, ensure_ascii=False), flush=True)
if mode == 'sleep':
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(json.dumps({'type': 'progress', 'message': 'child started', 'child_pid': child.pid}), flush=True)
    time.sleep(60)
if mode == 'fail':
    print(json.dumps({'type': 'error', 'error': {'code': 'FIXTURE_FAILURE', 'message': 'controlled error'}}), flush=True)
    sys.exit(2)
if mode != 'silent':
    output = Path(packet['output_dir'])
    output.mkdir(parents=True, exist_ok=True)
    (output / 'result.txt').write_text('真实子进程产物', encoding='utf-8')
    print(json.dumps({'type': 'result', 'data': {'executed': True}}), flush=True)

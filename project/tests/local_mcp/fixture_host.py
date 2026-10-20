"""Crash-only acceptance host; no test switches exist in the product server."""
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cad2gis.mcp.jobs import JobManager
from cad2gis.mcp.storage import McpSettings, atomic_json

root = Path(sys.argv[1])
with JobManager(McpSettings((root,), root / 'state'),
                worker_command=[sys.executable, str(Path(__file__).with_name('fixture_worker.py'))]) as manager:
    job = manager.submit('INSPECT', dict(mode='sleep'))
    while True:
        state = manager.get(job['job_id'])
        if state['events']:
            atomic_json(root / 'ready.json', state)
            break
        time.sleep(.02)
    time.sleep(60)

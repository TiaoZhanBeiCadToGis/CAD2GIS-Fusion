"""QProcess entry point: multisource_worker.py request.json cold_runtime."""
from pathlib import Path
import json
import sys


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf8')
    if len(sys.argv) != 3:
        print(json.dumps({'status': 'FAILED', 'reason': 'Usage: multisource_worker.py request.json cold_runtime'}), flush=True)
        return 1
    request, runtime = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(runtime))
    from cad2gis.design.multisource_routing_job import run_job
    return run_job(request, runtime)


if __name__ == '__main__':
    raise SystemExit(main())

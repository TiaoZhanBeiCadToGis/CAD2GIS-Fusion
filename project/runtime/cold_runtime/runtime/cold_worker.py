"""Bundled worker executable; never imports the user's running QGIS core."""
from pathlib import Path
import sys,json
runtime=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(runtime.parent/'vendor'))
sys.path.insert(0,str(runtime));sys.stdout.reconfigure(encoding='utf8')
from cad2gis.design.cold_start_job import run_job
if __name__=='__main__':
    try:raise SystemExit(run_job(sys.argv[1],runtime))
    except Exception as exc:
        print(json.dumps({'status':'FAILED','reason':str(exc)},ensure_ascii=False),flush=True)
        raise

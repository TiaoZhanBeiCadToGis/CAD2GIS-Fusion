"""Native export, independent audits and renders for the single-entry study."""
import gc
import csv
import json
import os
from pathlib import Path
import shutil
import sys
import time

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
folder = Path(sys.argv[1]).resolve()
request = json.loads((folder/'solver-request.json').read_text('utf8'))
runtime = Path(request['engine_root'])
sys.path[:0] = [str(runtime), str(runtime.parent/'vendor'), str(Path(__file__).parent)]
from qgis.core import QgsApplication, QgsProject
from qgis.PyQt.QtGui import QFontDatabase
import export_multisource as native
from audit_public_building_avoidance import audit as avoidance
from audit_shared_carriers import audit as carriers
from cad2gis.design.multisource_routing_job import verify_native_export, _validate_results


def link_tree(source, destination):
    for item in source.rglob('*'):
        target = destination/item.relative_to(source)
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            os.link(item, target)


app = QgsApplication([], False); app.initQgis()
QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
baseline = Path(json.loads((folder.parent/'baseline.json').read_text('utf8'))['directory'])
link_tree(baseline/'prepared', folder/'prepared')
link_tree(baseline/'vision', folder/'vision')
link_tree(baseline/'survey-data/references', folder/'survey-data/references')
export = json.loads((folder/'export-request.json').read_text('utf8'))
export['prepared_directory'] = str(folder/'prepared')
export['vision_directory'] = str(folder/'vision')
export['osm_reference_directory'] = str(folder/'survey-data/references')
timings = native.read(folder/'solve/stage-timings.json')
native.dump(folder/'stage-timings.json', timings)
native.dump(folder/'export-request.json', export)
_validate_results(folder/'solve', 0)
start = time.perf_counter()
native.export_surfaces(export)
native.export_results(export)
proof = verify_native_export(folder, require_results=True)
audits = {mode: avoidance(folder, mode) for mode in ['COST', 'LENGTH']}
assert all(a['status'] == 'PASS' for a in audits.values()), audits
native.dump(folder/'public-building-avoidance-audit.json', audits)
native.dump(folder/'shared-carrier-audit.json', {mode: carriers(native.read(folder/'solve/delivery'/mode/'design-records.json'))
                                              for mode in ['COST', 'LENGTH']})
native.dump(folder/'run-status.json', dict(status='COMPLETE', project_id='EJA02', output_directory=str(folder),
    prepared_directory=str(folder/'prepared'), native_export_verified=True, publication_status='PROVISIONAL',
    controlled_same_surface_graph_reuse=True, source_baseline=str(baseline), large_assets_copied=False))
native.dump(folder/'native-completion.json', dict(status='PASS', native_export_seconds=time.perf_counter()-start,
    graph_derived_from_unchanged_surface=True, surface_sha256=native.sha(folder/'prepared/design-surfaces.json'),
    native_export_proof=proof, independent_building_audits=audits))
timings.append(dict(stage='native_export_and_independent_audit',status='PASS',elapsed_seconds=time.perf_counter()-start))
native.dump(folder/'stage-timings.json', timings)
with (folder/'stage-timings.csv').open('w',encoding='utf-8-sig',newline='') as stream:
    columns=['stage','identifier','status','started_utc','finished_utc','elapsed_seconds','budget_seconds']
    writer=csv.DictWriter(stream,fieldnames=columns,extrasaction='ignore');writer.writeheader();writer.writerows(timings)
print(json.dumps(dict(status='PASS', output=str(folder), export_seconds=time.perf_counter()-start), ensure_ascii=False), flush=True)
QgsProject.instance().clear(); gc.collect(); app.exitQgis()

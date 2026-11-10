"""Assemble already verified current runs; never rerun or alter the solver."""
from pathlib import Path
import sys,json,shutil,hashlib,time,gc,csv
ROOT=Path(__file__).resolve().parents[2]
RUNTIME=ROOT/'.codex-build/fiberweave-cold-start-integration/package/fiberweave/engine/cold_runtime'
sys.path[:0]=[str(RUNTIME/'multisource_runtime'),str(RUNTIME),str(RUNTIME.parent/'vendor')]
from shapely.geometry import shape
from shapely.ops import unary_union
from qgis.core import QgsApplication,QgsProject,QgsMapSettings,QgsMapRendererParallelJob,QgsCoordinateReferenceSystem
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QFontDatabase
from cad2gis.design.multisource_routing_job import verify_native_export,_validate_results
import export_multisource as native
read=native.read;dump=native.dump
def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def assemble(pid):
    base=ROOT/'outputs/multisource-routing-20261106';current=base/pid;prior=base/('ui-pipeline-Plan/job-v4-final' if pid=='Plan' else 'ui-pipeline-EJA02/job-v2')
    solver=current/'solve-v4';selected=solver if pid=='Plan' else solver/'output'
    original_surface=current/'surfaces-v4/design-surfaces.json';prepared=prior/'prepared';d=read(prepared/'design-surfaces.json');expected=read(original_surface)
    comparisons={}
    for name,rows in expected['layers'].items():
        a=unary_union([shape(r['geometry']) for r in rows]);b=unary_union([shape(r['geometry']) for r in d['layers'].get(name,[])])
        if a.is_empty and b.is_empty:delta=0
        else:delta=a.hausdorff_distance(b)
        if delta>1e-6:raise ValueError('PREPARED_SOLVER_GEOMETRY_MISMATCH:'+pid+':'+name+':'+str(delta))
        comparisons[name]={'max_hausdorff_m':delta,'source_count':len(rows),'prepared_count':len(d['layers'].get(name,[]))}
    out=base/'交付'/pid;out.mkdir(parents=True,exist_ok=True)
    for name in ['prepared','fixed-inputs','vision']:
        shutil.copytree(prior/name,out/name,dirs_exist_ok=True)
    shutil.copytree(selected/'delivery',out/'solve/delivery',dirs_exist_ok=True)
    for source in solver.glob('*.json'):
        if source.name in {'completed-solve-verification.json','cold-start-inputs.json','solve-status.json','surface-connectivity-preflight.json'}:shutil.copy2(source,out/'solve'/source.name)
    for source in solver.glob('stage-timings.*'):shutil.copy2(source,out/'solve'/source.name)
    _validate_results(out/'solve',0)
    dump(out/'source-input-equivalence.json',{'status':'VERIFIED_CURRENT_PREPARATION_AND_COMPLETED_SOLVE','project_id':pid,'comparisons':comparisons,'original_surface_sha256':digest(original_surface),'prepared_surface_sha256':digest(prepared/'design-surfaces.json'),'source_solve_verification':str(solver/'completed-solve-verification.json'),'source_solve_verification_sha256':digest(solver/'completed-solve-verification.json'),'execution':'ASSEMBLY_OF_VERIFIED_CURRENT_RUN_NOT_NEW_INFERENCE_OR_RESOLVE','geometry_equivalence_tolerance_m':1e-6})
    timings=read(prior/'stage-timings.json');solver_times=read((solver/'stage-timings.json') if (solver/'stage-timings.json').is_file() else selected/'stage-timings.json')
    if isinstance(solver_times,dict):solver_times=solver_times.get('stages',solver_times.get('timings',[]))
    for row in solver_times:timings.append(dict(row,label='已完成求解 · '+str(row.get('phase',row.get('stage',''))),execution='ACTUAL_SOLVE_V4_LOG'))
    dump(out/'stage-timings.json',timings)
    request={'project_id':pid,'output_directory':str(out),'prepared_directory':str(out/'prepared'),'surface_raw_directory':str(prior/'surfaces-raw'),'solver_directory':str(out/'solve'),'fixed_input_directory':str(out/'fixed-inputs'),'vision_directory':str(out/'vision'),'osm_reference_directory':str(prior/'survey-data/references'),'research_assumptions_accepted':True}
    dump(out/'export-request.json',request)
    start=time.perf_counter();native.export_surfaces(request);native.export_results(request)
    timings.append({'phase':'native_export','label':'本次原生工程导出与重开','status':'PASS','elapsed_seconds':time.perf_counter()-start,'execution':'NATIVE_QGIS_CURRENT_EXPORT'})
    dump(out/'stage-timings.json',timings)
    with (out/'stage-timings.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        columns=['phase','stage','label','status','started_utc','finished_utc','elapsed_seconds','execution'];writer=csv.DictWriter(stream,fieldnames=columns,extrasaction='ignore');writer.writeheader();writer.writerows(timings)
    native.write_report(request)
    proof=verify_native_export(out,require_results=True)
    dump(out/'run-status.json',{'status':'COMPLETE','project_id':pid,'output_directory':str(out),'prepared_directory':str(out/'prepared'),'native_export_verified':True,'execution':'ASSEMBLY_OF_VERIFIED_CURRENT_RUN','source_solve':str(solver),'research_status':'PROVISIONAL'})
    for mode in ['COST','LENGTH']:
        project=QgsProject();assert project.read(str(out/('候选_'+mode+'.qgz')))
        # Export only locally bound, visible layers: no online request or tile drift.
        layers=[node.layer() for node in project.layerTreeRoot().findLayers() if node.isVisible() and '在线浏览' not in node.layer().name()]
        settings=QgsMapSettings();settings.setLayers(layers);settings.setDestinationCrs(project.crs());settings.setExtent(project.viewSettings().defaultViewExtent());settings.setOutputSize(QSize(2200,1100) if pid=='Plan' else QSize(1600,1600));settings.setOutputDpi(120)
        job=QgsMapRendererParallelJob(settings);job.start();job.waitForFinished();assert job.renderedImage().save(str(out/(pid+'_'+mode+'_本轮影像与候选.png')));project.clear()
    print(json.dumps({'project_id':pid,'status':'NATIVE_PROJECTS_AND_CURRENT_IMAGES_VERIFIED','directory':str(out),'projects':len(proof['files_sha256']),'assets':len(proof['assets_sha256']),'metrics':read(out/'multisource-result.json')['metrics']},ensure_ascii=False),flush=True)
    return out

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf8');app=QgsApplication([],False);app.initQgis();QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
    for pid in sys.argv[1:] or ['Plan','EJA02']:assemble(pid)
    QgsProject.instance().clear();gc.collect();app.exitQgis()

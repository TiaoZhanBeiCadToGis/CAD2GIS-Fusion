"""Export the verified regression fixes without relabelling old runs as fresh."""
from pathlib import Path
import os,sys,json,shutil,hashlib,csv,time,gc
ROOT=Path(__file__).resolve().parents[2]
PACKAGE=Path(os.environ['FIBERWEAVE_PACKAGE_ROOT']);RUNTIME=PACKAGE/'engine/cold_runtime'
sys.path[:0]=[str(RUNTIME/'multisource_runtime'),str(RUNTIME),str(PACKAGE/'engine/vendor')]
from qgis.core import QgsApplication,QgsProject,QgsMapSettings,QgsMapRendererParallelJob
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QFontDatabase
from cad2gis.design.multisource_routing_job import verify_native_export,_validate_results
import export_multisource as native
read=native.read;dump=native.dump

def export(pid,solver,surface,out):
    selected=solver if pid=='Plan' else solver/'output';out.mkdir(parents=True,exist_ok=True)
    for mode in ['COST','LENGTH']:
        for name in ['design-records.json','verification.json','accounting.json','solver-proof.json']:
            if not (selected/'delivery'/mode/name).is_file():raise ValueError('CURRENT_VERIFIED_DELIVERY_REQUIRED:'+mode+':'+name)
    shutil.copytree(selected/'delivery',out/'solve/delivery',dirs_exist_ok=True)
    shutil.copytree(surface,out/'prepared',dirs_exist_ok=True)
    fixed=out/'fixed-inputs';fixed.mkdir(exist_ok=True)
    for name in ['original-records.json','source-profile.json','buildings.json']:
        shutil.copy2(solver/'inputs'/name,fixed/name)
    bundle=PACKAGE/'surveys/multisource'/pid/'data'
    shutil.copytree(bundle/'vision-cache',out/'vision',dirs_exist_ok=True)
    times=[]
    for context in [solver,selected]:
        path=context/'stage-timings.json'
        if path.exists():
            rows=read(path);rows=rows.get('stages',rows.get('timings',[])) if isinstance(rows,dict) else rows
            times=rows;break
    times=[dict(row,label=row.get('label',row.get('stage',row.get('phase',''))),execution=row.get('execution','ACTUAL_RECORDED_SOLVER_STAGE')) for row in times]
    dump(out/'stage-timings.json',times)
    evidence=out/'solve/evidence';evidence.mkdir(parents=True,exist_ok=True)
    for p in solver.glob('*.json'):
        if p.name in ['request.json','research-solve-result.json','final-verification.json','courtyard-new-graph-results.json','same-graph-verification.json','controlled-results.json','eja-v6-results.json']:
            shutil.copy2(p,evidence/p.name)
    request={'project_id':pid,'output_directory':str(out),'prepared_directory':str(out/'prepared'),'solver_directory':str(out/'solve'),
             'fixed_input_directory':str(fixed),'vision_directory':str(out/'vision'),'osm_reference_directory':str(bundle/'references')}
    dump(out/'export-request.json',request);_validate_results(out/'solve',0)
    started=time.perf_counter();native.export_surfaces(request);native.export_results(request)
    times.append({'phase':'native_export','label':'修复结果原生工程导出与重开','status':'PASS','elapsed_seconds':time.perf_counter()-started,'execution':'CURRENT_NATIVE_EXPORT'})
    dump(out/'stage-timings.json',times)
    with (out/'stage-timings.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        columns=['phase','stage','label','status','started_utc','finished_utc','elapsed_seconds','perf_seconds','execution'];writer=csv.DictWriter(stream,fieldnames=columns,extrasaction='ignore');writer.writeheader();writer.writerows(times)
    native.write_report(request);verify_native_export(out,require_results=True)
    dump(out/'run-status.json',{'status':'COMPLETE','project_id':pid,'output_directory':str(out),'prepared_directory':str(out/'prepared'),
         'native_export_verified':True,'publication_status':'PROVISIONAL','execution':'VERIFIED_REPAIR_EXPERIMENT_NATIVE_EXPORT',
         'source_solver_directory':str(solver),'original_reference_preserved':True,'reference_target_fully_met':False})
    for mode in ['COST','LENGTH']:
        project=QgsProject();assert project.read(str(out/('候选_'+mode+'.qgz')))
        settings=QgsMapSettings();settings.setLayers([n.layer() for n in project.layerTreeRoot().findLayers() if n.isVisible() and '在线浏览' not in n.layer().name()]);settings.setDestinationCrs(project.crs());settings.setExtent(project.viewSettings().defaultViewExtent());settings.setOutputSize(QSize(2200,1100) if pid=='Plan' else QSize(1600,1600));settings.setOutputDpi(120)
        job=QgsMapRendererParallelJob(settings);job.start();job.waitForFinished();assert job.renderedImage().save(str(out/(pid+'_'+mode+'_修复后线路.png')));project.clear()
    print(json.dumps({'status':'REPAIRED_NATIVE_PROJECTS_VERIFIED','project_id':pid,'directory':str(out),'metrics':read(out/'multisource-result.json')['metrics']},ensure_ascii=False),flush=True)

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf8');app=QgsApplication([],False);app.initQgis();QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
    base=Path(os.environ['FIBERWEAVE_RESULT_ROOT'])
    export('Plan',Path('C:/Users/ssss/AppData/Local/Temp/CAD2GIS-routing-20261106/Plan/solve-v9-checkpoint-backup'),ROOT/'outputs/routing-regression-audit-20261106/Plan/surfaces-v5-courtyards',base/'Plan')
    export('EJA02',ROOT/'outputs/routing-regression-audit-20261106/EJA02/solve-v6',ROOT/'outputs/multisource-routing-20261106/EJA02/surfaces-v4',base/'EJA02')
    QgsProject.instance().clear();gc.collect();app.exitQgis()

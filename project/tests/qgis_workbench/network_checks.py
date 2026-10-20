"""Native QGIS adapter checks using the saved real working project."""
import json
import sys
from pathlib import Path
import traceback

from qgis.core import QgsApplication,QgsProject,QgsVectorLayer

root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root))
app=QgsApplication([],False); app.initQgis()
from qgis_plugin.cad2gis_design.workbench.network import capture,publish,fork_scenario
from qgis_plugin.cad2gis_design.workbench.editing import normalize_work_tree,working_layers
from cad2gis.design.live_network import build_network,plan_growth,plan_completion

output=Path(sys.argv[2]); output.mkdir(parents=True,exist_ok=True)
report={}
try:
    project=QgsProject.instance(); assert project.read(sys.argv[1])
    # Isolated project/GeoPackage copy, preserving the user's original working data.
    import shutil
    old=working_layers(project)
    source=Path(next(iter(old.values())).source().split('|')[0])
    shutil.copy2(source,output/'engineering.gpkg')
    shutil.copy2(source.parent/'workspace.json',output/'workspace.json')
    for role,layer in old.items():
        layer.setDataSource(str(output/'engineering.gpkg')+'|layername='+role,role,'ogr')
        layer.setCustomProperty('fiberweave/workspace',str(output))
    normalize_work_tree(project); assert project.write(str(output/'Engineering.qgz'))
    snapshot=capture(project); result=build_network(snapshot,{})
    report['baseline']=result['summary']; report['issues']=result['issues']
    assert result['summary']['objects']==125
    assert result['summary']['connected_premises']>0
    user=QgsVectorLayer('Point?crs=EPSG:4326','User notes','memory')
    project.addMapLayer(user,False); project.layerTreeRoot().addGroup('Analysis').addLayer(user)
    path=publish(project,snapshot,result,'TOPOLOGY')
    assert (path/'analysis.gpkg').exists()
    assert set(l.name() for l in working_layers(project).values())==set(old)
    assert project.layerTreeRoot().findGroup('Source')
    p=plan_growth(snapshot,{'percent':100,'fallback_demand':8})
    report['growth']={'demand':p['demand'],'capacities':p['capacities'],'candidates':len(p['candidates'])}
    assert len(p['demand'])==17 and all(d['after']==16 for d in p['demand'])
    publish(project,snapshot,p,'GROWTH')
    assert project.mapLayer(user.id()) is user
    new=fork_scenario(project,snapshot,p,[c['id'] for c in p['candidates']])
    assert project.mapLayer(user.id()) is user
    after=capture(project)
    assert len(after['objects'])==125
    assert [o['source_wkb'] for o in sorted(snapshot['objects'],key=lambda o:o['id'])]==[o['source_wkb'] for o in sorted(after['objects'],key=lambda o:o['id'])]
    assert project.read(str(new))
    assert all(o['properties']['NB_LOC_TOT']==16 for o in capture(project)['objects'] if o['role']=='IMB')
    report['scenario']=str(new); report['status']='PASS'
except Exception:
    report['status']='FAIL'; report['error']=traceback.format_exc()
finally:
    (output/'native-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k not in ('issues','growth')},ensure_ascii=True))
    project.clear()
sys.exit(0 if report['status']=='PASS' else 1)

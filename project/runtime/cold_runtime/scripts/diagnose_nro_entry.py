from pathlib import Path
import sys,json
sys.path.insert(0,str(Path.cwd()))
from cad2gis.design.construction_alignment import catalog_from_record,chain_geometry,free_ground,regularize_line
p=Path('D:/挑战杯/2026年挑战杯/CAD2GIS/project/data/output/local_confidential/plugin_demo_analysis/g47_permitted_pm_sites_20261031/accepted-cost-incumbent-05/cost-incumbent-6')
c=catalog_from_record(json.loads((p/'static-catalog.json').read_text(encoding='utf8')))
t=json.loads((p/'transport.json').read_text(encoding='utf8'));s=next(s for s in t['segments'] if s['from_node']=='root');cs={r['carrier_id']:r for r in c.problem['carriers']}
for k in s['carriers'][:4]:
 g=c.geometries[k];print(k,cs[k]['surface_kind'],g.length,list(g.coords)[:15],flush=True)

from shapely.geometry import LineString,Point,shape
from shapely.ops import unary_union
free=free_ground(c);surface=c.access_evidence['__surface__'];roofs=unary_union([shape(v).buffer(.3) for v in surface['roofs']]);pave=shape(surface['pavement'])
for count in range(2,9):
 g=chain_geometry(c,'root',s['carriers'][:count]);chord=LineString([g.coords[0],g.coords[-1]])
 print('PREFIX',count,'old',g.length,'direct',chord.length,'free',free.covers(chord),'pave',pave.intersection(chord).length,'roof',roofs.intersection(chord).length,'xy',list(chord.coords),flush=True)

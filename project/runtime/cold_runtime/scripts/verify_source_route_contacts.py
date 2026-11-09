from pathlib import Path
import json
import geopandas as gpd
from shapely.geometry import shape,Point
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
root=Path('D:/挑战杯/2026年挑战杯/CAD2GIS');out=root/'project/data/output/local_confidential/plugin_demo_analysis/g51_resume_20261101/routes/source-carriers-03';reports=[]
for d in out.iterdir():
 r=json.loads((d/'route-optimization.json').read_text(encoding='utf8'));source=root/'project/data/reference/golden'/d.name/'Shape';c=gpd.read_file(source/'CABLE.shp');crs=c.estimate_utm_crs() if c.crs.is_geographic else c.crs;points=[]
 for l in ['SITE','BOITE']:
  f=gpd.read_file(source/(l+'.shp')).to_crs(crs);points.extend((l,str(x.get('CODE')),x.geometry) for _,x in f.iterrows() if x.geometry is not None)
 for _,x in c.to_crs(crs).iterrows():
  if x.geometry is not None and x.geometry.geom_type=='LineString':points.extend(('CABLE_END',str(x.get('CODE')),Point(p)) for p in [x.geometry.coords[0],x.geometry.coords[-1]])
 lost=[]
 for ch in r['changes']:
  a=shape(ch['old_geometry']);b=shape(ch['new_geometry']);lost.extend((l,k) for l,k,p in points if a.distance(p)<1e-6 and b.distance(p)>1e-5)
 assert not lost,(d.name,lost)
 checks=dict(status='PASS',source_contacts_checked=len(points),lost_exact_source_SITE_BOITE_or_other_cable_endpoint_contacts=lost,candidate_only=True)
 (d/'contact-verification.json').write_text(json.dumps(checks,indent=2),encoding='utf8');reports.append(dict(template=d.name,source_cable_m=r['source_cable_m'],candidate_cable_m=r['candidate_cable_m'],saved_m=r['saved_cable_m'],changed_cables=r['changed_cables'],contact_check='PASS'))
 if d.name=='HCA02':
  ch=r['changes'][0];a=shape(ch['old_geometry']);b=shape(ch['new_geometry']);fig,ax=plt.subplots(figsize=(10,7),layout='constrained');f=gpd.read_file(source/'INFRASTRUCTURE.shp').to_crs(crs);f.plot(ax=ax,color='#b5bfc9',linewidth=1);ax.plot(*a.xy,color='#d633a1',linewidth=3,label=f"Before {a.length:.2f} m");ax.plot(*b.xy,color='#009b83',linewidth=3,label=f"After {b.length:.2f} m");bounds=a.union(b).bounds;pad=20;ax.set_xlim(bounds[0]-pad,bounds[2]+pad);ax.set_ylim(bounds[1]-pad,bounds[3]+pad);ax.set_aspect('equal');ax.legend();ax.set_title(f"HCA02: {ch['code']} | saved {ch['saved_m']:.2f} m | fixed endpoints");fig.savefig(d/'shortcut-detail.png',dpi=180)
(out/'four-template-comparison.json').write_text(json.dumps(reports,ensure_ascii=False,indent=2),encoding='utf8')
print(reports)

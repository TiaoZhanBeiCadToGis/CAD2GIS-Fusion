"""Bounded, reproducible local-CAD to cached OSM road hypothesis search.

Produces a separate map hypothesis, never overwrites source coordinates. Uses
length-spaced samples, direction evidence, rigid fitting and competing modes.
"""
from pathlib import Path
import argparse, hashlib, json, math, time
import numpy as np
from scipy.spatial import cKDTree
from scipy.optimize import least_squares
from pyproj import Transformer
import pyogrio
from shapely.geometry import LineString, mapping
from shapely.ops import transform
from shapely.affinity import affine_transform
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection


def samples(lines, spacing):
    points=[];directions=[];weights=[]
    for line in lines:
        if line.geom_type!='LineString' or line.length<=.1:continue
        count=max(1,math.ceil(line.length/spacing))
        for s in np.linspace(0,line.length,count,endpoint=False)+line.length/(2*count):
            p=line.interpolate(float(s));a=line.interpolate(max(0,float(s)-.5));b=line.interpolate(min(line.length,float(s)+.5))
            d=np.array([b.x-a.x,b.y-a.y]);n=np.linalg.norm(d)
            if n>0:points.append([p.x,p.y]);directions.append(d/n);weights.append(line.length/count)
    return np.array(points),np.array(directions),np.array(weights)


def solve(source, roads):
    p,d,w=samples(source,20);q,t,_=samples(roads,8)
    origin=p.mean(axis=0);p=p-origin;w=w/w.sum();tree=cKDTree(q)
    grid={tuple(np.floor(x/70).astype(int)):x for x in q};seeds=np.array(list(grid.values()))
    candidates=[]
    for angle in np.linspace(-math.pi,math.pi,36,endpoint=False):
        rot=np.array([[math.cos(angle),-math.sin(angle)],[math.sin(angle),math.cos(angle)]])
        rp=p@rot.T;rd=d@rot.T
        for batch in np.array_split(seeds,max(1,math.ceil(len(seeds)/150))):
            qs=rp[None,:,:]+batch[:,None,:];dist,idx=tree.query(qs.reshape(-1,2));dist=dist.reshape(len(batch),-1);idx=idx.reshape(len(batch),-1)
            direction=np.abs(np.einsum('ij,kij->ki',rd,t[idx]));score=(np.exp(-dist/25)*direction**2)@w
            for i in np.argsort(score)[-3:]:candidates.append((float(score[i]),np.array([angle,*batch[i]])))
    candidates.sort(key=lambda x:-x[0]);distinct=[]
    for score,x in candidates:
        if all(np.linalg.norm(x[1:]-y[1:])>100 or abs(math.atan2(math.sin(x[0]-y[0]),math.cos(x[0]-y[0])))>.3 for _,y in distinct):
            distinct.append((score,x))
        if len(distinct)>=32:break
    refined=[]
    for score,x in distinct:
        def residual(v):
            rot=np.array([[np.cos(v[0]),-np.sin(v[0])],[np.sin(v[0]),np.cos(v[0])]])
            pp=p@rot.T+v[1:];_,idx=tree.query(pp)
            # Nearest discrete road point gives bounded rigid ICP; tangent
            # consistency is assessed separately, never hidden in fit residual.
            return ((pp-q[idx])*np.sqrt(w[:,None])).ravel()
        fit=least_squares(residual,x,loss='soft_l1',f_scale=1,max_nfev=80,
                          bounds=([x[0]-.25,x[1]-120,x[2]-120],[x[0]+.25,x[1]+120,x[2]+120]))
        v=fit.x;rot=np.array([[np.cos(v[0]),-np.sin(v[0])],[np.sin(v[0]),np.cos(v[0])]])
        pp=p@rot.T+v[1:];dist,idx=tree.query(pp);direction=np.abs(np.einsum('ij,ij->i',d@rot.T,t[idx]))
        score=float(np.sum(w*np.exp(-dist/25)*direction**2))
        offset=v[1:]-rot@origin
        row={'score':score,'coverage_25m':float(w@(dist<=25)),'direction_support':float(w@(direction>=.7)),
             'median_sample_distance_m':float(np.median(dist)),'p95_sample_distance_m':float(np.percentile(dist,95)),
             'rotation_degrees':float(np.degrees(v[0])),
             'matrix':[float(rot[0,0]),float(rot[0,1]),float(rot[1,0]),float(rot[1,1]),*map(float,offset)],
             'center_metric':list(map(float,v[1:]))}
        refined.append(row)
    refined.sort(key=lambda x:-x['score']);modes=[]
    for row in refined:
        if all(np.linalg.norm(np.array(row['center_metric'])-x['center_metric'])>75 or
               abs((row['rotation_degrees']-x['rotation_degrees']+180)%360-180)>10 for x in modes):modes.append(row)
    return modes[:5],len(p),len(q)


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--gpkg',type=Path,required=True);ap.add_argument('--osm',type=Path,required=True);ap.add_argument('--output',type=Path,required=True);args=ap.parse_args()
    started=time.perf_counter();args.output.mkdir(parents=True,exist_ok=True)
    source=pyogrio.read_dataframe(args.gpkg,layer='INFRASTRUCTURE').geometry.tolist()
    data=json.loads(args.osm.read_text(encoding='utf8'));tx=Transformer.from_crs(4326,32648,always_xy=True);back=Transformer.from_crs(32648,4326,always_xy=True)
    roads=[transform(tx.transform,LineString([(p['lon'],p['lat']) for p in e['geometry']]))
           for e in data['elements'] if e.get('tags',{}).get('highway') and len(e.get('geometry',[]))>=2]
    modes,ns,nr=solve(source,roads);best=modes[0];gap=best['score']-modes[1]['score'] if len(modes)>1 else 0
    accepted=best['coverage_25m']>=.75 and best['direction_support']>=.7 and gap>=.05
    report={'schema_version':'fiberweave-local-road-search-1','status':'RELATIVE_MATCH_CANDIDATE' if accepted else 'COMPETING_MAP_HYPOTHESES',
            'original_geometry_modified':False,'absolute_accuracy_claimed':False,'map_authority':'relative_osm',
            'metric_crs':'EPSG:32648','source_samples':ns,'road_samples':nr,'score_gap':gap,'candidates':modes,
            'source_gpkg_sha256':hashlib.sha256(args.gpkg.read_bytes()).hexdigest(),
            'osm_sha256':hashlib.sha256(args.osm.read_bytes()).hexdigest(),'seconds':time.perf_counter()-started,
            'gates':{'coverage_25m':.75,'direction_support':.7,'independent_mode_score_gap':.05},
            'extent_basis':'Source texts 东丁公路 and 东溪镇中心卫生院; cached OSM Dongxi road snapshot',
            'method':'36 rigid rotations; spatially binned translation seeds; 32 independent ICP refinements; no scale deformation'}
    (args.output/'search.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    features=[]
    for i,g in enumerate(source):
        moved=transform(back.transform,affine_transform(g,best['matrix']))
        features.append({'type':'Feature','properties':{'SOURCE_ROW':i,'STATUS':report['status'],'SOURCE_KIND':'PROPOSED_RELATIVE_LOCATION'},'geometry':mapping(moved)})
    (args.output/'candidate.geojson').write_text(json.dumps({'type':'FeatureCollection','features':features}),encoding='utf8')
    fig,axes=plt.subplots(1,min(3,len(modes)),figsize=(18,6),dpi=150,squeeze=False)
    for ax,row in zip(axes[0],modes):
        transformed=[affine_transform(g,row['matrix']) for g in source]
        ax.add_collection(LineCollection([list(g.coords) for g in roads],colors='#adb6bf',linewidths=1.2))
        ax.add_collection(LineCollection([list(g.coords) for g in transformed],colors='#db601e',linewidths=1.5))
        bounds=np.array([g.bounds for g in transformed]);ax.set_xlim(bounds[:,0].min()-70,bounds[:,2].max()+70);ax.set_ylim(bounds[:,1].min()-70,bounds[:,3].max()+70);ax.set_aspect('equal')
        ax.set_title(f"coverage {row['coverage_25m']:.1%}, direction {row['direction_support']:.1%}\nscore {row['score']:.3f}, rotation {row['rotation_degrees']:.1f}°")
        ax.ticklabel_format(useOffset=False);ax.tick_params(labelsize=8)
    fig.suptitle('Dongxi source telecom ducts (orange) / cached OSM roads (gray): separate location hypotheses')
    fig.tight_layout();fig.savefig(args.output/'map-hypotheses.png');plt.close(fig)
    print(json.dumps(report,ensure_ascii=False))

if __name__=='__main__':main()

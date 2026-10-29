"""Render real recovered HATCH boundaries, alongside their previous geometry."""
import argparse,json,sys
from pathlib import Path
from corpus_history import history_delivery
import ezdxf
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from shapely.geometry import shape
from ezdxf.addons.drawing import Frontend,RenderContext,config
from ezdxf.addons.drawing.matplotlib import MatplotlibBackend

ROOT=Path(__file__).resolve().parents[1]/'data/cad_input'


def read(p):return json.loads(p.read_text(encoding='utf8'))


def plot(ax,g):
    if g.geom_type=='Polygon':
        ax.plot(*g.exterior.xy,color='#af2840')
        for hole in g.interiors:ax.plot(*hole.xy,color='#185f88')
    elif hasattr(g,'geoms'):
        for part in g.geoms:plot(ax,part)
    elif g.geom_type=='LineString':ax.plot(*g.xy,color='#af2840')
    elif g.geom_type=='Point':ax.plot(g.x,g.y,'o',color='#af2840')


def main(phase):
    folder=ROOT/'inspection'/('decode-examples-'+phase);folder.mkdir(exist_ok=True);examples=[]
    for sid in ('ID-Kletek','PYDXF-KHT00219_P1-dxf','CN-Wuhan-Fuyuanli'):
        before=history_delivery(ROOT,'partition-naming-20261027-v2',sid)/'audit/source_evidence'
        after=ROOT/'runs'/phase/sid/'delivery/audit/source_evidence'
        old=read(before/'source_index.json');new=read(after/'source_index.json');lookup={r['occurrence_id']:r for r in old['records']}
        candidates=[r for r in new['records'] if r['type']=='HATCH' and r.get('geometry') and
            lookup[r['occurrence_id']].get('geometry_limitations') and
            (bool(r.get('geometry_limitations')) == (sid=='CN-Wuhan-Fuyuanli'))]
        if not candidates:continue
        r=candidates[0];prior=lookup[r['occurrence_id']];g=shape(r['geometry']);x0,y0,x1,y1=g.bounds
        width=max(x1-x0,y1-y0,1e-4)*1.2;cx=(x0+x1)/2;cy=(y0+y1)/2
        doc=ezdxf.readfile(after/'source.dxf');e=doc.entitydb[r['handle']]
        fig,axes=plt.subplots(1,3,figsize=(12,4),dpi=150)
        Frontend(RenderContext(doc),MatplotlibBackend(axes[0]),config=config.Configuration(background_policy=config.BackgroundPolicy.WHITE)).draw_entities([e])
        if r.get('geometry_limitations'):
            axes[0].text(.5,.04,'Native CAD renderer: no visible fill in this example.\nSource boundary problems remain unresolved.',ha='center',fontsize=9,transform=axes[0].transAxes)
        if prior.get('geometry'):plot(axes[1],shape(prior['geometry']))
        else:axes[1].text(.5,.5,'NO DECODED GEOMETRY',ha='center',transform=axes[1].transAxes)
        plot(axes[2],g)
        for ax,title in zip(axes,('Original CAD entity','Previous FiberWeave','Current FiberWeave')):
            ax.set_title(title);ax.set_aspect('equal',adjustable='box');ax.set_xlim(cx-width/2,cx+width/2);ax.set_ylim(cy-width/2,cy+width/2);ax.axis('off')
        fig.suptitle(sid+' / HATCH '+r['handle']);fig.tight_layout();path=folder/(sid+'.png');fig.savefig(path,facecolor='white');plt.close(fig)
        examples.append(dict(id=sid,handle=r['handle'],source_sha256=new['source_sha256'],occurrence_id=r['occurrence_id'],
            image=path.relative_to(ROOT).as_posix(),decoder=r['geometry_decode'],
            scope='Native entity definition frame, before applying any INSERT transformation; not a scene screenshot.'))
    (folder/'examples.json').write_text(json.dumps(examples,ensure_ascii=False,indent=2),encoding='utf8');print('Decode examples',len(examples),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--phase',required=True);a=p.parse_args();main(a.phase)

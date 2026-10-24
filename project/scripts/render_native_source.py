"""Source CAD replay for comparison figures; no generated or redrawn assets."""
import os,sys,json
from pathlib import Path
os.environ['QT_QPA_PLATFORM']='offscreen'
from render_conversion_benchmark import render_cad,ezdxf,BENCH
OUT=Path(__file__).resolve().parents[2]/'outputs/conversion-quality-20261023'
rows=json.loads((OUT/'native-projects.json').read_text(encoding='utf8'))
for sample in (sys.argv[1:] or ['Indonesia','Morocco']):
    doc=ezdxf.readfile(BENCH/'sources'/f'{sample}.dxf')
    row=next(r for r in rows if r['sample']==sample and r['method']=='sky')
    render_cad(doc,row['extent'],OUT/'maps'/f'{sample}-source-detail.png',size=(15,10.5))
    print(sample,'source CAD replay rendered',flush=True)

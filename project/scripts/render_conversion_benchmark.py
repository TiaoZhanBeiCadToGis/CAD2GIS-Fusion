"""Render measured method outputs with QGIS and source CAD with ezdxf.

View-only copies use a common CRS and styling. No missing asset is invented.
Authoritative method datasets are unchanged and indexed in output-layers.json.
"""
import os,sys,json,re,math
from pathlib import Path
os.environ['QT_QPA_PLATFORM']='offscreen'
from conversion_benchmark_data import BENCH,PROJECT,METHODS,read_output,dump,local_grid_matrix
sys.path.append(str(Path.home()/'AppData/Roaming/QGIS/QGIS3/profiles/default/python/plugins/fiberweave/engine/vendor'))
import ezdxf
from ezdxf import bbox
from ezdxf.addons.drawing import RenderContext,Frontend,config
from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from matplotlib.font_manager import FontProperties
from shapely.geometry import Point,LineString,Polygon
from shapely import wkt
from shapely.affinity import affine_transform
from matplotlib.transforms import Affine2D
from qgis.core import (QgsApplication,QgsVectorLayer,QgsField,QgsFeature,QgsGeometry,
    QgsMarkerSymbol,QgsLineSymbol,QgsFillSymbol,QgsSingleSymbolRenderer,QgsProject,
    QgsCoordinateReferenceSystem,QgsRectangle,QgsMapSettings,QgsMapRendererSequentialJob,
    QgsVectorFileWriter,QgsPalLayerSettings,QgsTextFormat,QgsVectorLayerSimpleLabeling)
from qgis.PyQt.QtCore import QVariant,QSize
from qgis.PyQt.QtGui import QColor,QFont

OUT=PROJECT.parent/'outputs/conversion-benchmark-20261023'
PANELS=OUT/'panels';VIEWS=OUT/'qgis'
NAMES={'gdal':'GDAL / OGR','qgis_native':'QGIS native import','sky':'CAD To GIS Convert','studio':'CAD to GIS Studio','zero2':'02CadGis','runker':'runker54/cad2gis','mola':'Mola CAD2GIS','fiberweave':'FiberWeave'}
COLORS={'CABLE':'#236bb2','INFRASTRUCTURE':'#cf883b','SITE':'#702082','BOITE':'#a03c72','PTECH':'#8b6b46','IMB':'#178d85','ZPM':'#8ca9a2','ZNRO':'#abb5bf','CAD':'#81909e','TEXT':'#536374'}

def padded(bounds,ratio=1.28,padding=.04):
    x0,y0,x1,y1=bounds;cx=(x0+x1)/2;cy=(y0+y1)/2
    width=(x1-x0)*(1+padding*2);height=(y1-y0)*(1+padding*2)
    width=max(width,height*ratio);height=width/ratio
    return [cx-width/2,cy-height/2,cx+width/2,cy+height/2]

def classify(r):
    if r.get('role'):return r['role']
    layer=r['cad_layer'].upper()
    if 'SLING' in layer:return 'INFRASTRUCTURE'
    if 'CABLE' in layer:return 'CABLE'
    if 'POLE' in layer:return 'PTECH'
    if 'FDT' in layer and 'INFO' not in layer:return 'SITE'
    if any(s in layer for s in ['FAT','SLIMBOX','CLOSURE']):return 'BOITE'
    if 'HOME NUMBER' in layer:return 'IMB'
    return 'CAD'

def mola_source():
    records=[]
    path=BENCH/'mola/Morocco/source-run/plan_entities.jsonl'
    for line in path.read_text(encoding='utf-8').splitlines():
        r=json.loads(line);pts=[p[:2] for p in r.get('points',[])]
        if not pts:continue
        geom=Point(pts[0]) if len(pts)==1 else Polygon(pts) if r.get('closed') and len(pts)>=3 else LineString(pts)
        records.append(dict(geometry=geom,cad_layer=r['layer'],role=None,handles={r['handle']},text=r.get('text') or '',table='native_plan_entities',props={}))
    return records

def qgis_layers(records,sample,method):
    groups={};skip=[]
    for r in records:
        g=r['geometry']
        if g is None or g.is_empty:
            if r.get('geometry_error'):skip.append(dict(table=r['table'],handles=sorted(r['handles']),reason=r['geometry_error']))
            continue
        if sample=='Morocco':g=affine_transform(g,local_grid_matrix(sample))
        parts=list(g.geoms) if g.geom_type=='GeometryCollection' else [g]
        for geom in parts:
            family='Point' if 'Point' in geom.geom_type else 'LineString' if 'Line' in geom.geom_type else 'Polygon' if 'Polygon' in geom.geom_type else None
            if not family:continue
            cls=classify(r);key=(cls,family)
            if key not in groups:
                lyr=QgsVectorLayer(f'Multi{family}?crs=EPSG:{3857 if sample=="Indonesia" else 26192}',f'{cls}_{family}','memory')
                lyr.dataProvider().addAttributes([QgsField('handle',QVariant.String),QgsField('source_layer',QVariant.String),QgsField('output_layer',QVariant.String),QgsField('label',QVariant.String)])
                lyr.updateFields();groups[key]=lyr
            feature=QgsFeature(groups[key].fields());qg=QgsGeometry();qg.fromWkb(geom.wkb);qg.convertToMultiType();feature.setGeometry(qg)
            feature.setAttributes([';'.join(sorted(r['handles'])),r['cad_layer'],r['table'],r['text']]);groups[key].dataProvider().addFeatures([feature])
    layers=[]
    for (cls,family),lyr in groups.items():
        color=COLORS[cls]
        if family=='Point':symbol=QgsMarkerSymbol.createSimple({'name':'square' if cls in ['SITE','BOITE'] else 'circle','color':color,'outline_style':'no','size':'1.3' if cls in ['SITE','BOITE'] else '.65'})
        elif family=='LineString':symbol=QgsLineSymbol.createSimple({'line_color':color,'line_width':'.3' if cls in ['CABLE','INFRASTRUCTURE'] else '.12','line_style':'dash' if cls=='INFRASTRUCTURE' else 'solid'})
        else:symbol=QgsFillSymbol.createSimple({'style':'no','outline_color':color,'outline_width':'.18' if cls in ['ZPM','ZNRO'] else '.10'})
        lyr.setRenderer(QgsSingleSymbolRenderer(symbol));lyr.updateExtents();layers.append(lyr)
    order={'SITE':0,'BOITE':1,'IMB':2,'PTECH':3,'CABLE':4,'INFRASTRUCTURE':5,'CAD':6,'ZPM':7,'ZNRO':8}
    layers.sort(key=lambda l:order[l.name().split('_')[0]])
    path=VIEWS/f'{sample}-{method}-view.gpkg'
    if path.exists():path.unlink() # generated view only, never an upstream output
    saved=[]
    for i,lyr in enumerate(layers):
        opt=QgsVectorFileWriter.SaveVectorOptions();opt.driverName='GPKG';opt.layerName=lyr.name()
        opt.actionOnExistingFile=QgsVectorFileWriter.CreateOrOverwriteFile if i==0 else QgsVectorFileWriter.CreateOrOverwriteLayer
        result=QgsVectorFileWriter.writeAsVectorFormatV3(lyr,str(path),QgsProject.instance().transformContext(),opt)
        if result[0]!=QgsVectorFileWriter.NoError:raise RuntimeError(result)
        loaded=QgsVectorLayer(f'{path}|layername={lyr.name()}',lyr.name(),'ogr');loaded.setRenderer(lyr.renderer().clone());saved.append(loaded)
    return saved,skip

def render_map(layers,extent,output,size=(1280,1000),labels=False):
    for layer in layers:
        layer.setLabelsEnabled(False)
        if labels and layer.geometryType()==0:
            setting=QgsPalLayerSettings();setting.fieldName='label'
            fmt=QgsTextFormat();fmt.setFont(QFont('Arial'));fmt.setSize(7);fmt.setColor(QColor('#283749'));setting.setFormat(fmt)
            layer.setLabeling(QgsVectorLayerSimpleLabeling(setting));layer.setLabelsEnabled(True)
    settings=QgsMapSettings();settings.setLayers(layers);settings.setDestinationCrs(layers[0].crs());settings.setExtent(QgsRectangle(*extent));settings.setOutputSize(QSize(*size));settings.setOutputDpi(150);settings.setBackgroundColor(QColor('white'))
    job=QgsMapRendererSequentialJob(settings);job.start();job.waitForFinished();job.renderedImage().save(str(output))

def render_cad(doc,extent,output,matrix=None,highlight=None,size=(12.8,10)):
    fig=plt.figure(figsize=size,dpi=100);ax=fig.add_axes([0,0,1,1])
    ctx=RenderContext(doc);cfg=config.Configuration(background_policy=config.BackgroundPolicy.WHITE,color_policy=config.ColorPolicy.COLOR)
    Frontend(ctx,MatplotlibBackend(ax),config=cfg).draw_layout(doc.modelspace(),finalize=True)
    if matrix:
        a,b,d,e,x,y=matrix;affine=Affine2D.from_values(a,d,b,e,x,y)
        for artist in list(ax.collections)+list(ax.lines)+list(ax.patches):artist.set_transform(affine+artist.get_transform())
    if highlight:
        ent=doc.entitydb[highlight];pts=[tuple(v.dxf.location)[:2] for v in ent.vertices]
        ax.plot([p[0] for p in pts],[p[1] for p in pts],color='#df4535',linewidth=3,zorder=1000)
        ax.annotate(highlight,xy=pts[-1],xytext=(24,18),textcoords='offset points',fontsize=15,color='#bd281c',arrowprops=dict(arrowstyle='->',color='#bd281c'),bbox=dict(facecolor='white',edgecolor='#df4535',pad=4),zorder=1001)
    fig.set_size_inches(*size,forward=True);ax.set_position([0,0,1,1])
    ax.set_aspect('equal',adjustable='box');ax.set_xlim(extent[0],extent[2]);ax.set_ylim(extent[1],extent[3]);ax.set_axis_off();fig.savefig(output,dpi=100,facecolor='white');plt.close(fig)

def scale_bar(ax,extent):
    width=extent[2]-extent[0];candidate=width*.18
    order=10**math.floor(math.log10(candidate));length=max(n*order for n in [1,2,5] if n*order<=candidate) if candidate/order>=1 else order
    frac=length/width;ax.plot([.05,.05+frac],[.07,.07],transform=ax.transAxes,color='#263344',linewidth=2)
    ax.text(.05,.09,f'{length:g} m',transform=ax.transAxes,fontsize=8,color='#263344',bbox=dict(facecolor='white',edgecolor='none',pad=1))

def assemble(sample,extent,counts):
    fig,axs=plt.subplots(3,3,figsize=(15,13.2),dpi=200)
    fig.subplots_adjust(left=.03,right=.98,top=.92,bottom=.10,wspace=.08,hspace=.18)
    keys=['source']+METHODS
    for i,(ax,key) in enumerate(zip(axs.flat,keys)):
        ax.imshow(plt.imread(PANELS/f'{sample}-{key}.png'));ax.set_xticks([]);ax.set_yticks([])
        for spine in ax.spines.values():spine.set_edgecolor('#ccd3dc');spine.set_linewidth(.6)
        title='Source CAD (ODA DXF replay)' if key=='source' else NAMES[key]
        if sample=='Morocco' and key=='mola':title+=' *'
        ax.set_title(f'({chr(97+i)}) {title}',fontsize=11,loc='left',weight='bold',color='#142d45',pad=7)
        if key!='source':ax.text(.97,.03,f"{counts[key]:,} records",ha='right',transform=ax.transAxes,fontsize=8,color='#41566b',bbox=dict(facecolor='white',edgecolor='none',pad=2))
        scale_bar(ax,extent)
    fig.text(.03,.966,f'{sample} | Same drawing, eight conversion methods',fontsize=20,weight='bold',color='#142d45')
    fig.text(.03,.94,'Actual source and output geometry. Common extent and display styling. No basemap added.',fontsize=10,color='#516376')
    fig.text(.03,.058,'Blue: optical cable   Orange dashed: support   Magenta: equipment   Teal: premises   Gray: other CAD / zones',fontsize=9,color='#33465a')
    fig.text(.03,.035,'Source replay keeps CAD colors. Generic GIS is styled by CAD layer; business GIS by delivered role. Counts cover the output, not this crop.',fontsize=8.5,color='#516376')
    if sample=='Morocco':
        fig.text(.03,.015,'* Mola: source export only. All panels use source GEODATA for display alignment; raw-output georeferencing is scored separately.',fontsize=8.5,color='#955323')
    fig.savefig(OUT/f'figure-{sample.lower()}-comparison.png',dpi=240,facecolor='white')
    fig.savefig(OUT/f'figure-{sample.lower()}-comparison.svg',facecolor='white')
    plt.close(fig)

def main():
    PANELS.mkdir(parents=True,exist_ok=True);VIEWS.mkdir(parents=True,exist_ok=True)
    app=QgsApplication([],False);app.initQgis();plt.rcParams['svg.fonttype']='none'
    if '--dispute-only' in sys.argv:
        doc=ezdxf.readfile(BENCH/'sources/Morocco.dxf')
        extent=padded([617890,3706300,618470,3706560],ratio=1.69,padding=.02)
        render_cad(doc,extent,PANELS/'Morocco-10071036-evidence.png',highlight='10071036',size=(12.8,12.8/1.69))
        sys.stdout.flush();os._exit(0)
    if '--source-only' in sys.argv:
        metadata=json.loads((OUT/'render-manifest.json').read_text(encoding='utf-8'))
        for sample in ['Indonesia','Morocco']:
            doc=ezdxf.readfile(BENCH/'sources'/f'{sample}.dxf');extent=metadata[sample]['extent']
            render_cad(doc,extent,PANELS/f'{sample}-source.png',local_grid_matrix(sample))
            assemble(sample,extent,{k:v['features'] for k,v in metadata[sample]['methods'].items()})
            if sample=='Indonesia':render_cad(doc,metadata['detail_extent'],PANELS/'detail-source.png')
        sys.stdout.flush();os._exit(0)
    cases=json.loads((BENCH/'evaluation-cases.json').read_text(encoding='utf-8'))['cases']
    metadata={}
    for sample in ['Indonesia','Morocco']:
        doc=ezdxf.readfile(BENCH/'sources'/f'{sample}.dxf')
        refs=[doc.entitydb[c['handle']] for c in cases if c['sample']==sample and c['expected']!='EXCLUDE_PHYSICAL' and any(r['sheet']=='业务对象' for r in c['references'])]
        bounds=bbox.extents(refs,fast=False);cad_bounds=[bounds.extmin.x,bounds.extmin.y,bounds.extmax.x,bounds.extmax.y]
        if sample=='Morocco':
            from shapely.geometry import box
            view_bounds=affine_transform(box(*cad_bounds),local_grid_matrix(sample)).bounds
        else:view_bounds=cad_bounds
        extent=padded(view_bounds)
        metadata[sample]=dict(extent=extent,extent_basis='Bounding box of positive objects in the frozen locked manual workbook (业务对象 sheet); extended-label disagreement shown separately',methods={})
        metadata[sample]['cad_bounds']=cad_bounds;metadata[sample]['display_geodata_matrix']=local_grid_matrix(sample)
        render_cad(doc,extent,PANELS/f'{sample}-source.png',local_grid_matrix(sample));counts={}
        for method in METHODS:
            records,_=read_output(method,sample)
            if method=='mola' and sample=='Morocco':records=mola_source()
            layers,skipped=qgis_layers(records,sample,method);counts[method]=len(records)
            render_map(layers,extent,PANELS/f'{sample}-{method}.png')
            project=QgsProject();project.setCrs(layers[0].crs())
            for layer in reversed(layers):project.addMapLayer(layer)
            project.viewSettings().setDefaultViewExtent(__import__('qgis').core.QgsReferencedRectangle(QgsRectangle(*extent),layers[0].crs()))
            project.setTitle(f'{sample} - {NAMES[method]} - benchmark display copy')
            project.write(str(VIEWS/f'{sample}-{method}.qgz'))
            metadata[sample]['methods'][method]=dict(features=len(records),unrenderable=skipped,qgz=str(VIEWS/f'{sample}-{method}.qgz'))
            if sample=='Indonesia' and method in ['gdal','mola','fiberweave']:
                e=doc.entitydb['129BD'];x,y=e.dxf.insert.x,e.dxf.insert.y
                detail=padded([x-100,y-100,x+150,y+140],1.28,0)
                render_map(layers,detail,PANELS/f'detail-{method}.png',labels=False)
                metadata['detail_extent']=detail
            print('rendered',sample,method,flush=True)
        assemble(sample,extent,counts)
        if sample=='Indonesia':render_cad(doc,metadata['detail_extent'],PANELS/'detail-source.png')
    dump(OUT/'render-manifest.json',metadata)
    # QGIS provider shutdown can crash on Windows; all artifacts already saved.
    sys.stdout.flush();os._exit(0)

if __name__=='__main__':main()

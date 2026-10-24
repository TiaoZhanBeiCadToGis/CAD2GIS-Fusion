"""Positive control: enable existing FAT text labels, without reconversion."""
import os,json
from pathlib import Path
os.environ['QT_QPA_PLATFORM']='offscreen'
from qgis.core import QgsApplication,QgsProject,QgsVectorLayer,QgsMapSettings,QgsMapRendererSequentialJob,QgsPalLayerSettings,QgsVectorLayerSimpleLabeling,QgsTextFormat
from qgis.PyQt.QtGui import QFontDatabase,QFont,QColor
from qgis.PyQt.QtCore import QSize
OUT=Path(__file__).resolve().parents[2]/'outputs/conversion-quality-20261023'
app=QgsApplication([],False);app.initQgis()
for f in ['arial.ttf','arialbd.ttf','msyh.ttc']:QFontDatabase.addApplicationFont('C:/Windows/Fonts/'+f)
metrics=json.loads((OUT/'quality-metrics.json').read_text(encoding='utf8'))['results']
expected=next(r for r in metrics if r['sample']=='Indonesia' and r['method']=='fiberweave')['detail_source_box_ids']
rows=[]
for method in ['sky','zero2','studio']:
    p=QgsProject.instance();p.clear();assert p.read(str(OUT/'projects'/f'Indonesia-{method}-detail.qgz'))
    changed=[]
    for l in p.mapLayers().values():
        if not isinstance(l,QgsVectorLayer) or 'fat' not in l.name().lower():continue
        names=l.fields().names();key=next((k for k in ['text','Text','text_value','plain_text'] if k in names),None)
        if key is None:continue
        setting=QgsPalLayerSettings();setting.fieldName=key
        fmt=QgsTextFormat();fmt.setFont(QFont('Arial',8));fmt.setSize(8);fmt.setColor(QColor('black'));setting.setFormat(fmt)
        l.setLabeling(QgsVectorLayerSimpleLabeling(setting));l.setLabelsEnabled(True);changed.append(dict(layer=l.name(),field=key))
    p.setTitle(f'Indonesia | {method} | LABEL SETTINGS POSITIVE CONTROL')
    path=OUT/'projects'/f'Indonesia-{method}-labels-enabled-control.qgz';assert p.write(str(path))
    settings=QgsMapSettings();settings.setLayers(p.layerTreeRoot().checkedLayers());settings.setDestinationCrs(p.crs());settings.setExtent(p.viewSettings().defaultViewExtent());settings.setOutputSize(QSize(1500,1050));settings.setOutputDpi(150);settings.setBackgroundColor(QColor('white'))
    job=QgsMapRendererSequentialJob(settings);job.start();job.waitForFinished();job.renderedImage().save(str(OUT/'maps'/f'Indonesia-{method}-labels-enabled-control.png'))
    result=job.takeLabelingResults();labels={l.labelText for l in result.allLabels()} if result else set()
    row=dict(method=method,changed_layers=changed,expected_ids=expected,readable_ids=[s for s in expected if s in labels],definition='Only FAT text label settings changed; no output geometry, properties or relations changed')
    rows.append(row);print(method,len(row['readable_ids']),len(expected),flush=True)
(OUT/'label-recovery-control.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf8')
p.clear();os._exit(0)

"""Read every canonical business/source QGIS project after corpus promotion."""
import hashlib,json,os,sys
from pathlib import Path
os.environ['QT_QPA_PLATFORM']='offscreen'
from qgis.core import QgsApplication,QgsProject

PROJECT=Path(__file__).resolve().parents[1]
ROOT=PROJECT/'data/cad_input'


def read(path):return json.loads(path.read_text(encoding='utf8'))


def main():
    current=read(ROOT/'current.json');freeze=read(ROOT/'runs'/current['phase']/'run-inputs.json')
    for name,expected in freeze['engine_and_config_hashes'].items():
        assert hashlib.sha256((PROJECT/name).read_bytes()).hexdigest()==expected,name
    app=QgsApplication([],False);app.initQgis();rows=[]
    for item in current['drawings']:
        root=(ROOT/item['delivery']).resolve();manifest=read(root/'conversion_manifest.json')
        accounting=read(root/'audit/source_cad/source-accounting.json')
        assert manifest['source']['sha256'].lower()==accounting['source_sha256']==item['source_sha256']
        row=dict(id=item['id'],source_sha256=item['source_sha256'],projects={})
        for filename in ('FiberWeave.qgz','SourceCAD.qgz'):
            project=QgsProject();assert project.read(str(root/filename)),(item['id'],filename)
            layers=list(project.mapLayers().values());counts={layer.name():layer.featureCount() for layer in layers}
            assert all(layer.isValid() for layer in layers),(item['id'],filename,'invalid layer')
            assert all(Path(layer.source().split('|')[0]).resolve().is_relative_to(root) for layer in layers),(item['id'],filename,'escaped path')
            if filename=='FiberWeave.qgz':
                assert counts==manifest['layer_counts'],(item['id'],counts)
                assert not [l.name() for l in layers if l.featureCount()==0 and project.layerTreeRoot().findLayer(l.id()).itemVisibilityChecked()]
                if item['id']=='CN-Wuhan-Tianmendun':
                    cable=next(l for l in layers if l.name()=='CABLE')
                    assert project.viewSettings().defaultViewExtent().contains(cable.extent()),'Cable endpoint clipped by default view'
            else:assert sum(counts.values())==accounting.get('exported_feature_count',accounting['exported_record_count']),(item['id'],counts)
            row['projects'][filename]=dict(layers=len(layers),features=sum(counts.values()),relative_paths_valid=True)
            project.clear();layers.clear();del project
        rows.append(row);print(item['id'],'canonical QGIS PASS',flush=True)
    output=ROOT/'inspection/current-qgis-validation.json'
    output.write_text(json.dumps(dict(phase=current['phase'],passed=True,engine_freeze_matches=True,drawings=rows),ensure_ascii=False,indent=2),encoding='utf8')
    app.exitQgis()


if __name__=='__main__':main()

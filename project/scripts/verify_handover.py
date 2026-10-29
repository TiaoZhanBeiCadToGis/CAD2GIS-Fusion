"""Exercise real five-drawing packages and the complete version handover contract."""
from pathlib import Path
import argparse
import hashlib
import io
import json
import sys
import zipfile

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from fastapi.testclient import TestClient
from services.review_session import create_app
from cad2gis.delivery_review import DeliveryReview


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    dataset = json.loads((PROJECT/'data/cad_input/dataset.json').read_text(encoding='utf8'))
    checks = []
    for sample in dataset['records']:
        root = PROJECT/'data/cad_input/deliveries'/sample['id']
        with TestClient(create_app(root, args.output/'sessions'/sample['id'])) as client:
            base = '/delivery-review/package/current'
            meta = client.get(base).json()
            assert meta['source_sha256'] == sample['sha256']
            assert client.get(base+'/handover').status_code == 200
            source = client.get(base+'/source', params={'limit': 10}).json()
            business = client.get(base+'/business').json()
            assert source['returned'] > 0 and business['features']
            for path in meta['artifacts'].values():
                assert client.get(path).status_code == 200, path
            checks.append(dict(id=sample['id'], source_bound=True, links_passed=True,
                               business_count=len(business['features'])))
            if sample['id'] != 'ID-Lamteh-SF':
                continue
            original = {p.relative_to(root).as_posix(): digest(p) for p in root.rglob('*') if p.is_file()}
            service = DeliveryReview(args.output/'sessions'/sample['id'], PROJECT, registered_deliveries={'current':root})
            context = service.load('package','current')
            matrix = context['binding']['geodata_transform']['matrix']
            a,b,d,e,dx,dy = matrix
            geometries = [f['native_geometry'] for f in business['features']]
            from shapely.geometry import shape
            from shapely.ops import unary_union
            x0,y0,x1,y1 = unary_union([shape(g) for g in geometries]).bounds
            pad=max(x1-x0,y1-y0,1)*.2
            x0,y0,x1,y1=x0-pad,y0-pad,x1+pad,y1+pad
            points=[]
            for i,(u,v) in enumerate([(0,0),(1,0),(1,1),(0,1),(.3,.4),(.7,.6)]):
                x,y=x0+(x1-x0)*u,y0+(y1-y0)*v
                points.append(dict(id=f'PIPELINE-{i}',role='control' if i<4 else 'check',
                    source_sha256=sample['sha256'], source_x=x,source_y=y,target_x=a*x+b*y+dx+.25,
                    target_y=d*x+e*y+dy+.5, reference_kind='other',
                    evidence='Software integration fixture: recorded transform plus known offset; not survey control'))
            state=client.get(base+'/state').json()
            token=dict(binding_sha256=meta['binding_sha256'],expected_revision=state['revision'])
            response=client.put(base+'/state',json={**token,'source_sha256':sample['sha256'],
                'source_crs':'LOCAL','target_crs':'EPSG:23846','method':'similarity','tolerance_m':.01,'points':points})
            assert response.status_code == 200, response.text
            token['expected_revision']=response.json()['revision']
            fit=client.post(base+'/fit',json=token)
            assert fit.status_code == 200, fit.text
            report=fit.json()['report']; assert report['status']=='VALIDATED_AT_CHECK_POINTS'
            token['report_sha256']=report['report_sha256']
            preview=client.post(base+'/preview',json=token)
            assert preview.status_code==200,preview.text
            token['preview_sha256']=preview.json()['preview_sha256']
            result=client.post(base+'/apply',json=token)
            assert result.status_code==200,result.text
            version=result.json()['version'];assert version['qgis_status']['passed']
            flow=client.get(base+'/handover').json()
            adopted=client.post(base+'/adopt',json=dict(version_id=version['id'],
                expected_selection_revision=flow['selection']['revision'],binding_sha256=meta['binding_sha256']))
            assert adopted.status_code==200,adopted.text
            archive=client.get(base+'/selected/bundle');assert archive.status_code==200
            with zipfile.ZipFile(io.BytesIO(archive.content)) as bundle:
                assert bundle.testzip() is None
                assert json.loads(bundle.read('conversion_manifest.json'))['conversion_run_id']==version['id']
            restored=client.post(base+'/adopt',json=dict(version_id=None,
                expected_selection_revision=adopted.json()['revision'],binding_sha256=meta['binding_sha256']))
            assert restored.status_code==200
            assert original=={p.relative_to(root).as_posix():digest(p) for p in root.rglob('*') if p.is_file()}
            checks[-1].update(full_handover=True,parent_unchanged=True,download_version_matches=True,
                              qgis_reloaded=True,restored_parent=True,fixture_not_survey=True,version_id=version['id'])
    (args.output/'handover.json').write_text(json.dumps(dict(passed=True,drawings=checks),ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(dict(passed=True,drawings=len(checks)),ensure_ascii=False))


if __name__=='__main__':
    main()

"""Promote verified corpus packages to stable local directories; retain run history."""
import argparse,json,shutil,sys
from pathlib import Path
PROJECT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(PROJECT))
from cad2gis.delivery_workflow import save
from cad2gis.source_replay import file_hash,load_bundle


def publish(root,phase):
    root=Path(root).resolve();data=json.loads((root/'dataset.json').read_text(encoding='utf8'))
    receipts=[]
    for sample in data['records']:
        source=root/'runs'/phase/sample['id']/'delivery'
        receipt=json.loads((source.parent/'result.json').read_text(encoding='utf8'))
        qgis=json.loads((source/'qgis-validation.json').read_text(encoding='utf8'))
        assert receipt['status']=='COMPLETED' and qgis['passed'] and qgis['source_cad']['passed'],sample['id']
        load_bundle(source/'audit/source_evidence',sample['sha256'])
        target=root/'deliveries'/sample['id']
        assert source.resolve().is_relative_to(root/'runs') and target.resolve().is_relative_to(root/'deliveries')
        if target.exists() and not (target/'conversion_manifest.json').exists():
            raise ValueError('Refusing to overwrite an unmanaged directory: '+str(target))
        receipts.append((sample,source,target))
    rows=[]
    for sample,source,target in receipts:
        shutil.copytree(source,target,dirs_exist_ok=True)
        load_bundle(target/'audit/source_evidence',sample['sha256'])
        for relative in ('conversion_manifest.json','audit/source_cad/source-cad.gpkg','FiberWeave.qgz','SourceCAD.qgz'):
            assert file_hash(source/relative)==file_hash(target/relative)
        rows.append(dict(id=sample['id'],historical_split=sample['split'],source_sha256=sample['sha256'],
                         delivery=target.relative_to(root).as_posix(),run=source.parent.relative_to(root).as_posix()))
    manifest=dict(schema_version='fiberweave-current-corpus-1',phase=phase,dataset_sha256=file_hash(root/'dataset.json'),
                  all_source_exposed=True,blind_evaluation=False,engineering_approval=False,drawings=rows)
    save(root/'current.json',manifest)
    for name in ('index.html','test-review.html','indonesia-forensics.html'):
        path=root/name
        if not path.exists():continue
        text=path.read_text(encoding='utf8')
        for sample,source,target in receipts:
            text=text.replace(source.relative_to(root).as_posix(),target.relative_to(root).as_posix())
        path.write_text(text,encoding='utf8')
    save(root/'splits/development-regression.json',dict(
        dataset_sha256=manifest['dataset_sha256'],historical_split_preserved=True,
        evaluation_role='SOURCE_EXPOSED_DEVELOPMENT_REGRESSION',source_ids=[r['id'] for r in rows],
        reason=f'All {len(rows)} selected source files have been inspected during development. A new project-group holdout is required for blind evaluation.'))
    print('Current corpus:',len(rows),'packages at',root/'deliveries')

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--phase',required=True);a=p.parse_args()
    publish(PROJECT/'data/cad_input',a.phase)

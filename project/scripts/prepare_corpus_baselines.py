"""Keep only the source ledgers and measured GPKGs required by current audits.

This copies evidence; historical runs are moved separately with a cleanup receipt.
These are audit extracts, not complete conversion delivery bundles.
"""
import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]/'data/cad_input'


def prepare():
    records = json.loads((ROOT/'dataset.json').read_text(encoding='utf8'))['records']
    files = []
    for phase in ('partition-naming-20261027-v2','source-completeness-20261027-v3','frozen-20261027-v5'):
        source = ROOT/'runs'/phase
        target = ROOT/'inspection/baselines'/phase
        target.mkdir(parents=True,exist_ok=True)
        selected = list(source.glob('run-inputs.json'))
        for record in records:
            base=source/record['id']/'delivery'
            if phase!='frozen-20261027-v5':
                selected.extend(base/name for name in (
                    'audit/source_cad/source-accounting.json',
                    'audit/source_evidence/source_index.json',
                    'audit/source_evidence/source.dxf'))
            if (phase=='partition-naming-20261027-v2' and record['id'].startswith('ID-')
                    or phase=='source-completeness-20261027-v3' and record['id']=='ID-Hutabohu'
                    or phase=='frozen-20261027-v5' and record['id'] in ('ID-Hutabohu','MA-AGA')):
                selected.extend((base/'gpkg').glob('*.gpkg'))
        for path in selected:
            assert path.is_file(),path
            output = target/path.relative_to(source)
            output.parent.mkdir(parents=True,exist_ok=True)
            digest=hashlib.sha256(path.read_bytes()).hexdigest()
            if not output.exists() or hashlib.sha256(output.read_bytes()).hexdigest()!=digest:
                shutil.copy2(path,output)
            assert hashlib.sha256(output.read_bytes()).hexdigest()==digest
            files.append(dict(path=output.relative_to(ROOT).as_posix(),sha256=digest,bytes=output.stat().st_size))
    receipt=dict(scope='Compact audit extracts, not complete deliverable bundles',files=files,bytes=sum(r['bytes'] for r in files))
    (ROOT/'inspection/baselines/manifest.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf8')
    print(len(files),'baseline evidence files;',round(receipt['bytes']/1024**3,3),'GiB; hashes verified',flush=True)


if __name__=='__main__':prepare()

"""Publish a reviewable local package; back up before reversible installation."""
from pathlib import Path
from datetime import datetime
import json,hashlib,shutil,zipfile,sys
ROOT=Path(__file__).resolve().parents[2]
PACKAGE=ROOT/'.codex-build/fiberweave-cold-start-integration/package/fiberweave'
RELEASE=ROOT/'outputs/fiberweave-multisource-1.5.1-20261106'
PROFILE=Path('C:/Users/ssss/AppData/Roaming/QGIS/QGIS3/profiles/default')
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def files(directory):return [p for p in directory.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix not in {'.pyc','.pyo','.tmp'}]
def dump(path,data):path.write_text(json.dumps(data,ensure_ascii=False,indent=2),'utf8')
sys.stdout.reconfigure(encoding='utf8');RELEASE.mkdir(exist_ok=True)
assert 'version=1.5.1' in (PACKAGE/'metadata.txt').read_text('utf8')
members=files(PACKAGE);receipt={p.relative_to(PACKAGE).as_posix():sha(p) for p in members}
target=RELEASE/'fiberweave-1.5.1-multisource-routing.zip'
with zipfile.ZipFile(target,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
    for p in members:archive.write(p,'fiberweave/'+p.relative_to(PACKAGE).as_posix())
with zipfile.ZipFile(target) as archive:
    assert archive.testzip() is None
    for name,expected in receipt.items():assert hashlib.sha256(archive.read('fiberweave/'+name)).hexdigest()==expected
installed=(PROFILE/'python/plugins/fiberweave').resolve()
assert installed==Path('C:/Users/ssss/AppData/Roaming/QGIS/QGIS3/profiles/default/python/plugins/fiberweave').resolve()
assert installed.parent== (PROFILE/'python/plugins').resolve()
old=(installed/'metadata.txt').read_text('utf8')
assert 'version=1.5.0.1' in old,'Unexpected installed version; preserve competing changes'
backup=PROFILE/'fiberweave-backups'/('multisource_'+datetime.now().strftime('%Y%m%d_%H%M%S'))/'fiberweave'
shutil.copytree(installed,backup)
for p in members:
    dest=installed/p.relative_to(PACKAGE);dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,dest)
for name,expected in receipt.items():assert sha(installed/name)==expected
dump(RELEASE/'release-install-verification.json',{'status':'ZIP_AND_INSTALLED_BYTES_VERIFIED','version':'1.5.1','zip':str(target),'zip_sha256':sha(target),'file_count':len(receipt),'files_sha256':receipt,'installed_directory':str(installed),'backup':str(backup),'user_qgis_closed':False,'git_commit_or_push':False,'restart_required_to_reload_python':True})
print(json.dumps({'status':'ZIP_AND_INSTALLED_BYTES_VERIFIED','file_count':len(receipt),'zip':str(target),'zip_bytes':target.stat().st_size,'backup':str(backup)},ensure_ascii=False),flush=True)

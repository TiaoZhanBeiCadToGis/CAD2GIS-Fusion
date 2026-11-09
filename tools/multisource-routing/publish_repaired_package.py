"""Back up the installed version and verify a reviewed package locally."""
from pathlib import Path
from datetime import datetime
import os,sys,json,hashlib,shutil,zipfile,re
sys.stdout.reconfigure(encoding='utf8')
package=Path(os.environ['FIBERWEAVE_PACKAGE_ROOT']).resolve();result=Path(os.environ['FIBERWEAVE_RESULT_ROOT']).resolve()
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'project'))
from cad2gis.design.multisource_routing_job import _copy_immutable_asset
version=os.environ.get('FIBERWEAVE_PACKAGE_VERSION','1.5.3')
previous=os.environ.get('FIBERWEAVE_EXPECTED_INSTALLED_VERSION','1.5.2')
assert re.fullmatch(r'\d+\.\d+\.\d+',version) and re.fullmatch(r'\d+\.\d+\.\d+',previous)
release=result/('插件'+version);release.mkdir(exist_ok=True)
assert re.search(r'^version='+re.escape(version)+r'$',(package/'metadata.txt').read_text('utf8'),re.M)
members=[p for p in package.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix not in {'.pyc','.pyo','.tmp'}]
assert not any(p.suffix.lower() in {'.onnx','.pth','.pt'} for p in members)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
hashes={p.relative_to(package).as_posix():sha(p) for p in members}
target=release/('fiberweave-'+version+'-routing-regression-fixes.zip')
with zipfile.ZipFile(target,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
    for p in members:archive.write(p,'fiberweave/'+p.relative_to(package).as_posix())
with zipfile.ZipFile(target) as archive:
    assert archive.testzip() is None
    for relative,digest in hashes.items():assert hashlib.sha256(archive.read('fiberweave/'+relative)).hexdigest()==digest
profile=Path('C:/Users/ssss/AppData/Roaming/QGIS/QGIS3/profiles/default').resolve()
installed=(profile/'python/plugins/fiberweave').resolve()
assert installed.is_relative_to(profile/'python/plugins') and installed.name=='fiberweave'
assert re.search(r'^version='+re.escape(previous)+r'$',(installed/'metadata.txt').read_text('utf8'),re.M),'Unexpected competing installed version'
backup=profile/'fiberweave-backups'/('routing_regression_'+datetime.now().strftime('%Y%m%d_%H%M%S'))/'fiberweave'
shutil.copytree(installed,backup,ignore=shutil.ignore_patterns('__pycache__','*.pyc'),copy_function=_copy_immutable_asset)
for p in members:
    dest=installed/p.relative_to(package);dest.parent.mkdir(parents=True,exist_ok=True);_copy_immutable_asset(p,dest)
for relative,digest in hashes.items():assert sha(installed/relative)==digest
receipt={'status':'ZIP_AND_INSTALLED_BYTES_VERIFIED','version':version,'previous_version':previous,'zip':str(target),'zip_sha256':sha(target),
         'file_count':len(hashes),'files_sha256':hashes,'installed_directory':str(installed),'backup':str(backup),
         'qgis_windows_closed':False,'git_commit_or_push':False,'reference_cost_target_fully_met':False}
(release/'发布安装核验.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),'utf8')
print(json.dumps({k:v for k,v in receipt.items() if k!='files_sha256'},ensure_ascii=False),flush=True)

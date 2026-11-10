"""Install only verified generic-project code; preserve preset data and metadata."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import py_compile
import re
import shutil
import zipfile

ROOT=Path(__file__).resolve().parents[2]
TOOLS=ROOT/'tools/multisource-routing'


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def mappings():
    result={}
    for name in ['multisource_routing_job.py','multisource_surface_contract.py']:
        for folder in ['engine','engine/cold_runtime']:result[folder+'/cad2gis/design/'+name]=ROOT/'project/cad2gis/design'/name
    for file in (TOOLS/'engine_overrides').glob('*.py'):result['engine/cold_runtime/cad2gis/design/'+file.name]=file
    for file in (TOOLS/'script_overrides').glob('*.py'):result['engine/cold_runtime/scripts/'+file.name]=file
    for file in TOOLS.glob('generic*.py'):
        if file.name!='generic_project_panel.py':result['engine/cold_runtime/multisource_runtime/'+file.name]=file
    for name in ['eja_solver.py','manual_surface_review.py','manual_graph_constraints.py','courtyard_entry_routing.py']:result['engine/cold_runtime/multisource_runtime/'+name]=TOOLS/name
    for source,target in [('generic_project_panel.py','generic_project.py'),('multisource_panel.py','multisource.py'),('manual_surface_panel.py','manual_surface.py'),('workbench_layout.py','adaptive_layout.py')]:
        result['engine/qgis_plugin/cad2gis_design/workbench/'+target]=TOOLS/source
    return result


def install(plugin,output,*,version=None):
    if version is not None and (not isinstance(version,str)or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+',version)):
        raise ValueError('PATCH_VERSION_MUST_BE_THREE_NUMBERS')
    plugin=Path(plugin).resolve();output=Path(output).resolve();output.mkdir(parents=True,exist_ok=True)
    if not (plugin/'metadata.txt').is_file():raise ValueError('EXISTING_FIBERWEAVE_INSTALL_REQUIRED')
    original_metadata=(plugin/'metadata.txt').read_bytes()
    pattern=rb'(?m)^(version\s*=\s*)([^\r\n]*)'
    matches=list(re.finditer(pattern,original_metadata))
    if len(matches)!=1:raise ValueError('PATCH_METADATA_VERSION_REQUIRED')
    previous_version=matches[0].group(2).decode('ascii').strip()
    metadata=original_metadata if version is None else re.sub(pattern,lambda m:m.group(1)+version.encode('ascii'),original_metadata)
    stamp=datetime.now().strftime('%Y%m%d_%H%M%S_%f');backup=output/('backup-'+stamp);patch=output/'fiberweave';files=mappings()
    protected={p.relative_to(plugin).as_posix():sha(p)for p in (plugin/'surveys/multisource').rglob('*.json')}
    protected['metadata.txt']=sha(plugin/'metadata.txt')
    for name,source in files.items():
        if not source.is_file():raise ValueError('PATCH_SOURCE_MISSING:'+str(source))
        # Compile before touching the installed plugin.
        py_compile.compile(str(source),cfile=str(output/'syntax'/((name.replace('/','_'))+'c')),doraise=True)
    rows=[]
    for name,source in files.items():
        dest=plugin/name;previous=sha(dest)if dest.is_file()else None
        if previous:
            old=backup/name;old.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(dest,old)
        staged=patch/name;staged.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,staged)
        dest.parent.mkdir(parents=True,exist_ok=True);temporary=dest.with_name(dest.name+'.generic-install.tmp')
        shutil.copy2(staged,temporary);os.replace(temporary,dest)
        if sha(dest)!=sha(source):raise ValueError('INSTALLED_BYTES_MISMATCH:'+name)
        rows.append(dict(path=name,previous_sha256=previous,installed_sha256=sha(dest)))
    if version is not None:
        old=backup/'metadata.txt';old.parent.mkdir(parents=True,exist_ok=True);old.write_bytes(original_metadata)
        staged=patch/'metadata.txt';staged.parent.mkdir(parents=True,exist_ok=True);staged.write_bytes(metadata)
        temporary=plugin/'metadata.txt.generic-install.tmp';temporary.write_bytes(metadata);os.replace(temporary,plugin/'metadata.txt')
        protected['metadata.txt']=hashlib.sha256(metadata).hexdigest()
        if (plugin/'metadata.txt').read_bytes()!=metadata:raise ValueError('PATCH_METADATA_WRITE_FAILED')
        rows.append(dict(path='metadata.txt',previous_sha256=hashlib.sha256(original_metadata).hexdigest(),installed_sha256=sha(plugin/'metadata.txt')))
    changed=[name for name,digest in protected.items()if sha(plugin/name)!=digest]
    if changed:raise ValueError('PROTECTED_PRESET_OR_METADATA_CHANGED:'+str(changed))
    archive=output/'FiberWeave_通用项目增量补丁_20261108.zip'
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED)as stream:
        for name in files:stream.write(patch/name,'fiberweave/'+name)
        if version is not None:stream.write(patch/'metadata.txt','fiberweave/metadata.txt')
        stream.write(ROOT/'project/docs/captain/features/通用项目导入与双候选求解.md','通用项目导入与双候选求解.md')
    proof=dict(status='INSTALLED_BYTES_VERIFIED',installed_plugin=str(plugin),file_count=len(rows),files=rows,
        protected_preset_json_count=len(protected)-1,protected_files_unchanged=True,metadata_unchanged=metadata==original_metadata,
        previous_plugin_version=previous_version,plugin_version=version or previous_version,
        metadata_other_bytes_unchanged=True,
        user_qgis_reloaded=False,backup_directory=str(backup),incremental_patch=str(archive),
        source_models_or_imagery_copied=False,feature='GENERIC_PROJECTS_20261108')
    (output/'安装核验.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2),'utf8')
    (plugin/'generic-project-feature.json').write_text(json.dumps(dict(feature=proof['feature'],installed_utc=datetime.now().astimezone().isoformat(),
        code_files_sha256={r['path']:r['installed_sha256']for r in rows}),ensure_ascii=False,indent=2),'utf8')
    print(json.dumps({k:v for k,v in proof.items()if k!='files'},ensure_ascii=False))
    return proof


if __name__=='__main__':
    import argparse
    import sys
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf8')
    parser=argparse.ArgumentParser();parser.add_argument('--plugin-root',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--version')
    args=parser.parse_args();install(args.plugin_root,args.output,version=args.version)

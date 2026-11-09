"""Build the complete plugin from canonical tracked sources, without local installs."""
from pathlib import Path
import argparse,hashlib,json,zipfile

REQUIRED=('__init__.py','metadata.txt','plugin.py','ftth_extension.py',
 'engine/cad2gis/pipeline.py','engine/services/worker_cli.py','engine/config/default_config.yaml',
 'engine/cad2gis/ftth/workspace.py','engine/cad2gis/ftth/schema.json',
 'engine/qgis_plugin/cad2gis_design/ftth/dock.py',
 'engine/qgis_plugin/cad2gis_design/workbench/ftth_entry.py',
 'engine/cold_runtime/multisource_runtime/generic_project_job.py',
 'engine/cold_runtime/multisource_runtime/generic_project_replay.py',
 'engine/vendor/ezdxf/__init__.py','engine/vendor/olefile/__init__.py')

def members(root):
    project=root/'project'
    roots=[(project/'qgis_plugin/fiberweave','')]
    roots += [(project/name,'engine/'+name) for name in ('cad2gis','config','services')]
    roots += [(project/'qgis_plugin/cad2gis_design','engine/qgis_plugin/cad2gis_design'),
              (project/'runtime/cold_runtime','engine/cold_runtime'),
              (project/'vendor/qgis','engine/vendor'),
              (project/'data/reference','engine/data/reference')]
    for source,prefix in roots:
        for path in sorted(source.rglob('*')):
            if not path.is_file():continue
            relative=path.relative_to(source)
            if any(part in {'__pycache__','.git','.pytest_cache','node_modules','.venv'} for part in relative.parts):continue
            if path.suffix.lower() in {'.pyc','.pyo','.pyd','.log','.tmp','.bak','.onnx','.pth','.pt','.gguf','.safetensors'}:continue
            if path.name.startswith('.env') or path.name in {'secrets.yaml','secrets.json','native-topology-build-manifest.json','generic-project-feature.json'}:continue
            name='/'.join(part for part in (prefix,relative.as_posix()) if part)
            if path.name=='metadata.txt' and name!='metadata.txt':continue
            yield name,path
    for name in ('build_qgis_project.py','qgis_interactive_label_hook.py','freeze_design_input.py','package_corpus_qgis.py','build_source_cad_project.py'):
        path=project/'scripts'/name
        if path.is_file():yield 'engine/scripts/'+name,path

def build_package(root,destination):
    root=Path(root).resolve();destination=Path(destination).resolve()
    entries=dict(members(root))
    missing=sorted(set(REQUIRED)-set(entries))
    if missing:raise ValueError('Incomplete release: '+', '.join(missing))
    destination.parent.mkdir(parents=True,exist_ok=True)
    temporary=destination.with_suffix('.building')
    manifest={}
    with zipfile.ZipFile(temporary,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
        for name,path in sorted(entries.items()):
            data=path.read_bytes();manifest[name]=hashlib.sha256(data).hexdigest()
            info=zipfile.ZipInfo('fiberweave/'+name,date_time=(2026,11,10,0,0,0));info.compress_type=zipfile.ZIP_DEFLATED;info.external_attr=0o100644<<16
            archive.writestr(info,data)
        info=zipfile.ZipInfo('fiberweave/release-manifest.json',date_time=(2026,11,10,0,0,0));info.compress_type=zipfile.ZIP_DEFLATED
        archive.writestr(info,json.dumps({'format':'fiberweave.source-release.v1','files_sha256':manifest,'optional_survey_cache_bundled':False},sort_keys=True,indent=2))
    with zipfile.ZipFile(temporary) as archive:
        if archive.testzip() is not None:raise ValueError('Release CRC failure')
        for name,digest in manifest.items():
            if hashlib.sha256(archive.read('fiberweave/'+name)).hexdigest()!=digest:raise ValueError('Release hash failure: '+name)
    temporary.replace(destination)
    return destination

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[2]);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();path=build_package(args.root,args.output)
    print(json.dumps({'path':str(path),'bytes':path.stat().st_size,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}))

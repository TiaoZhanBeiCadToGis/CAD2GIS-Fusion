"""Prepare/apply a small, hash-guarded FTTH extension to the latest plugin.

Never replaces metadata, workbench, imagery, routing code or survey data.
Prepared packages are bound to the inspected plugin bytes; rebuild after any
concurrent change. Uses only standard Python and copies no imagery/models.
"""
import argparse,ast,hashlib,json,os,shutil
from pathlib import Path
from datetime import datetime

HOOKS={'initGui':('from .ftth_extension import register_ftth','register_ftth(self)'),
       'unload':('from .ftth_extension import unregister_ftth','unregister_ftth(self)')}

def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
def write_json(path,data):path.write_text(json.dumps(data,ensure_ascii=False,indent=2),'utf8')
def inventory(target):
    # Byte-check all existing source/config/template files, without reading huge
    # imagery/model binaries. This is read-only and does not copy protected files.
    return {p.relative_to(target).as_posix():digest(p) for p in target.rglob('*') if p.is_file() and p.suffix.lower() in ('.py','.json','.yaml','.yml','.txt','.ini','.qgs','.qml','.svg') and '__pycache__' not in p.parts}

def patch_entrypoint(data):
    text=data.decode('utf-8-sig');newline='\r\n' if '\r\n' in text else '\n';lines=text.splitlines(keepends=True);tree=ast.parse(text);inserts=[]
    for name,code in HOOKS.items():
        nodes=[n for c in tree.body if isinstance(c,ast.ClassDef) for n in c.body if isinstance(n,ast.FunctionDef) and n.name==name]
        if len(nodes)!=1:raise RuntimeError('共享入口结构变化，请先核对：'+name)
        node=nodes[0];body=''.join(lines[node.lineno-1:node.end_lineno])
        if code[1] in body:continue
        index=node.body[0].lineno-1
        # Preserve function docstrings and all existing statements byte-for-byte.
        if isinstance(node.body[0],ast.Expr) and isinstance(node.body[0].value,ast.Constant) and isinstance(node.body[0].value.value,str):index=node.body[0].end_lineno
        inserts.append((index,''.join('        '+s+newline for s in code)))
    for index,addition in sorted(inserts,reverse=True):lines.insert(index,addition)
    result=''.join(lines).encode('utf8');ast.parse(result);return result

def prepare(repo,target,package):
    repo=Path(repo).resolve();target=Path(target).resolve();package=Path(package).resolve()
    if package.exists():raise FileExistsError('打包目录已存在，不能覆盖。')
    if not (target/'plugin.py').is_file():raise ValueError('不是现有FiberWeave插件目录。')
    before=inventory(target);payload=package/'payload';payload.mkdir(parents=True);files={}
    sources=[(repo/'project/cad2gis/ftth','engine/cad2gis/ftth'),(repo/'project/qgis_plugin/cad2gis_design/ftth','engine/qgis_plugin/cad2gis_design/ftth')]
    for source,prefix in sources:
        for p in source.rglob('*'):
            if p.is_file() and p.suffix in ('.py','.json') and '__pycache__' not in p.parts:
                name=prefix+'/'+p.relative_to(source).as_posix();out=payload/name;out.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,out);files[name]=digest(out)
    extension=repo/'project/qgis_plugin/fiberweave/ftth_extension.py'
    if not extension.is_file():extension=repo/'project/qgis_plugin/tracenet_cad2gis/ftth_extension.py'
    shutil.copyfile(extension,payload/'ftth_extension.py');files['ftth_extension.py']=digest(payload/'ftth_extension.py')
    (payload/'plugin.py').write_bytes(patch_entrypoint((target/'plugin.py').read_bytes()));files['plugin.py']=digest(payload/'plugin.py')
    write_json(package/'manifest.json',dict(format='fiberweave.ftth.extension.v1',target=str(target),created=datetime.now().isoformat(),baseline=before,expected={n:digest(target/n) for n in files},files=files))
    return package

def apply(package,target):
    package=Path(package).resolve();target=Path(target).resolve();manifest=json.loads((package/'manifest.json').read_text('utf8'))
    if manifest['format']!='fiberweave.ftth.extension.v1' or str(target)!=manifest['target']:raise RuntimeError('组件目标与准备时不符。')
    current=inventory(target)
    if current!=manifest['baseline']:raise RuntimeError('另一个会话已修改插件文件；未写入，请基于最新插件重新准备。')
    for name,sha in manifest['files'].items():
        allowed=name in ('plugin.py','ftth_extension.py') or name.startswith(('engine/cad2gis/ftth/','engine/qgis_plugin/cad2gis_design/ftth/'))
        path=(target/name).resolve()
        if not allowed or not path.is_relative_to(target) or digest(package/'payload'/name)!=sha:raise RuntimeError('组件允许范围或校验失败。')
        if digest(path)!=manifest['expected'][name]:raise RuntimeError('目标文件发生并发变化；未写入。')
    backup=package/'backup';backup.mkdir(exist_ok=False);written=[]
    try:
        # Entrypoint goes last so it cannot load a half-installed component.
        for name in sorted(manifest['files'],key=lambda n:n=='plugin.py'):
            dest=target/name;source=package/'payload'/name
            if digest(dest)!=manifest['expected'][name]:raise RuntimeError('应用过程中检测到并发修改：'+name)
            if dest.exists():out=backup/name;out.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(dest,out)
            dest.parent.mkdir(parents=True,exist_ok=True);temporary=dest.with_name(dest.name+'.ftth-install-tmp');shutil.copyfile(source,temporary);os.replace(temporary,dest);written.append(name)
        after=inventory(target);protected={n:h for n,h in manifest['baseline'].items() if n not in manifest['files']}
        if any(after.get(n)!=h for n,h in protected.items()):raise RuntimeError('受保护文件发生变化，请核对并发操作。')
        result=dict(installed_files=len(written),protected_files=len(protected),protected_unchanged=True,metadata_unchanged=after.get('metadata.txt')==manifest['baseline'].get('metadata.txt'),files=manifest['files'])
        write_json(package/'installation-proof.json',result);return result
    except Exception:
        # Roll back only our exact bytes; never undo another chat's newer edit.
        for name in reversed(written):
            dest=target/name
            if digest(dest)!=manifest['files'][name]:continue
            old=backup/name
            if old.exists():shutil.copyfile(old,dest)
            else:dest.unlink()
        raise

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('command',choices=['prepare','apply']);parser.add_argument('--repo',default=str(Path(__file__).resolve().parents[2]));parser.add_argument('--target',required=True);parser.add_argument('--package',required=True);a=parser.parse_args()
    print(json.dumps(str(prepare(a.repo,a.target,a.package)) if a.command=='prepare' else apply(a.package,a.target),ensure_ascii=False,indent=2))

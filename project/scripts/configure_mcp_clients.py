"""Install FiberWeave's local MCP configuration without replacing other servers."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import sys

import yaml

ROOT = Path(__file__).resolve().parents[2]
BEGIN = '# --- FiberWeave managed MCP ---'
END = '# --- end FiberWeave managed MCP ---'


def server_config(root, executable, client, inputs, qgis_python=None):
    project = root / 'project'
    args = ['-m', 'services.mcp_server', '--transport', 'stdio']
    for path in inputs:
        args += ['--input-root', str(path.resolve(strict=True))]
    args += ['--state-root', str(project / 'data/output/mcp' / client)]
    env = dict(PYTHONPATH=str(project), PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
    if qgis_python:
        env['CAD2GIS_QGIS_PYTHON'] = str(qgis_python.resolve(strict=True))
    return dict(command=str(executable.resolve(strict=True)), args=args,
                cwd=str(project), env=env)


def cursor_content(original, config):
    data = json.loads(original) if original.strip() else {}
    if not isinstance(data, dict) or not isinstance(data.get('mcpServers', {}), dict):
        raise ValueError('Existing Cursor configuration is not an MCP object')
    data.setdefault('mcpServers', {})['fiberweave'] = config
    return json.dumps(data, ensure_ascii=False, indent=2) + '\n'


def deepseek_content(original, config):
    # Preserve the user's existing YAML, expressions and comments byte-for-byte
    # outside our own section. A new row requires an insert patch in DSH.
    if original.count(BEGIN) != original.count(END) or original.count(BEGIN) > 1:
        raise ValueError('Incomplete FiberWeave section; refusing to replace it')
    if BEGIN in original:
        original = re.sub(re.escape(BEGIN) + r'.*?' + re.escape(END) + r'\r?\n?',
                          '', original, count=1, flags=re.S)
    if re.search(r'(?m)^\s*-?\s*id:\s*[\'"]?mcp-fiberweave[\'"]?\s*$', original):
        raise ValueError('An unmanaged mcp-fiberweave entry already exists')
    # Compose inspects YAML structure without constructing/evaluating DSH's
    # custom tags. Empty flow sequences are a common fresh-profile format.
    try:
        document = yaml.compose(original)
    except yaml.YAMLError as error:
        raise ValueError('Existing DeepSeek patch is not a single YAML document') from error
    if document is not None:
        if not isinstance(document, yaml.SequenceNode):
            raise ValueError('Existing DeepSeek patch must be a YAML sequence')
        if document.flow_style and not document.value:
            start, end = document.start_mark.index, document.end_mark.index
            original = original[:start] + original[start + 1:end - 1] + original[end:]
    entry = dict(id='mcp-fiberweave', name='@deepseek-ai/dsh-mcp-client',
                 config=dict(serverName='fiberweave', transport='stdio',
                             **config, toolCallTimeoutMs=60000))
    block = yaml.safe_dump([dict(insert=[entry])], allow_unicode=True, sort_keys=False)
    updated = original.rstrip() + '\n\n' + BEGIN + '\n' + block + END + '\n'
    try:
        yaml.compose(updated)
    except yaml.YAMLError as error:
        raise ValueError(
            'Cannot append to this DeepSeek YAML format; use a block sequence '
            'without an explicit document terminator. Existing file was not changed.'
        ) from error
    return updated


def install(path, content, backup_root):
    previous = path.read_text(encoding='utf-8-sig') if path.exists() else ''
    updated = content(previous)
    if updated == previous:
        return dict(path=str(path), changed=False)
    backup = None
    if path.exists():
        backup_root.mkdir(parents=True, exist_ok=True)
        backup = backup_root / (path.parent.name + '-' + path.name)
        shutil.copy2(path, backup)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.fiberweave.tmp')
    temporary.write_text(updated, encoding='utf-8')
    temporary.replace(path)
    return dict(path=str(path), changed=True, backup=str(backup) if backup else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client', choices=['deepseek', 'cursor'], action='append', required=True)
    parser.add_argument('--python', type=Path, default=Path(sys.executable))
    parser.add_argument('--input-root', type=Path, action='append')
    parser.add_argument('--qgis-python', type=Path)
    args = parser.parse_args()
    inputs = args.input_root or [ROOT / 'project/data/cad_input']
    backup_root = ROOT / 'project/data/temp' / (
        'mcp-config-backup-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    results = []
    for client in dict.fromkeys(args.client):
        config = server_config(ROOT, args.python, client, inputs, args.qgis_python)
        if client == 'deepseek':
            profile = Path(os.environ.get('DSH_HOME', Path.home() / '.dsh')) / 'profiles/desktop'
            if not (profile / 'package.json').is_file():
                raise FileNotFoundError('Initialize the DeepSeek Harness desktop profile first')
            path, render = profile / 'cordis.patch.yml', deepseek_content
        else:
            if not (Path.home() / '.cursor').is_dir():
                raise FileNotFoundError('Initialize Cursor before configuring its MCP client')
            path, render = Path.home() / '.cursor/mcp.json', cursor_content
        results.append(dict(client=client, **install(
            path, lambda previous: render(previous, config), backup_root)))
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

"""Package shared-core output using the existing native QGIS exporter."""
import json
import os
from pathlib import Path
import subprocess
from xml.etree import ElementTree
import zipfile

from cad2gis.runtime_paths import find_qgis_python
from .contracts import ToolError
from .storage import PROJECT_ROOT, atomic_json

LAYERS = ('SITE', 'BOITE', 'PTECH', 'IMB', 'CABLE', 'INFRASTRUCTURE', 'ZPM', 'ZNRO')


def build_delivery(output_dir: Path, profile: str = 'generic') -> dict:
    try:
        python = find_qgis_python()
    except FileNotFoundError as exc:
        raise ToolError('RUNTIME_NOT_AVAILABLE', 'QGIS Python is required for qgis_project') from exc
    gpkg = list((output_dir / 'gpkg').glob('*.gpkg'))
    if len(gpkg) != 1:
        raise ToolError('QGIS_BUILD_FAILED', 'Expected one converted GeoPackage')
    shape = output_dir / 'Shape'
    qgz = shape / 'FiberWeave.qgz'
    preview = output_dir / 'preview.png'
    launcher = PROJECT_ROOT / 'services/mcp_qgis_builder.py'
    # Windows executes .bat through cmd even with shell=False. Only these
    # trusted installation paths may reach that parser; all data uses stdin.
    command = [str(python), str(launcher)]
    if os.name == 'nt' and any(any(c in value for c in '&|<>^%!()"\r\n') for value in command):
        raise ToolError('RUNTIME_NOT_AVAILABLE', 'QGIS launcher/project install paths contain unsupported shell metacharacters')
    arguments = [str(gpkg[0]), str(qgz), '--shape-dir', str(shape), '--preview', str(preview),
               '--profile', profile if profile in ('morocco', 'indonesia') else 'generic', '--basemap', 'off']
    env = {**os.environ, 'QT_QPA_PLATFORM': 'offscreen', 'PYTHONIOENCODING': 'utf-8'}
    try:
        process = subprocess.run(command, input=json.dumps(arguments, ensure_ascii=False),
                                 cwd=PROJECT_ROOT, env=env, capture_output=True,
                                 text=True, encoding='utf-8', errors='replace', timeout=180,
                                 creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        if process.returncode:
            raise ToolError('QGIS_BUILD_FAILED', (process.stdout + process.stderr)[-4000:])
        missing = [str(shape / f'{layer}{suffix}') for layer in LAYERS
                   for suffix in ('.shp', '.shx', '.dbf', '.prj', '.cpg', '.qml', '.qmd')
                   if not (shape / f'{layer}{suffix}').is_file()]
        if missing or not qgz.is_file() or not preview.is_file():
            raise ToolError('QGIS_BUILD_FAILED', 'Incomplete eight-layer QGIS package')
        with zipfile.ZipFile(qgz) as archive:
            project_name = next(name for name in archive.namelist() if name.endswith('.qgs'))
            project = ElementTree.fromstring(archive.read(project_name))
        names = {layer.findtext('layername') for layer in project.findall('./projectlayers/maplayer')}
        if names != set(LAYERS):
            raise ToolError('QGIS_BUILD_FAILED', 'QGZ layer set does not match the eight-layer contract')
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError('QGIS_BUILD_FAILED', str(exc)) from exc
    manifest_path = output_dir / 'conversion_manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    existing = set(manifest['artifacts'].values())
    added = [path.relative_to(output_dir).as_posix() for path in sorted(output_dir.rglob('*'))
             if path.is_file() and path != manifest_path and path.relative_to(output_dir).as_posix() not in existing]
    manifest['artifacts'].update({f'qgis_{index:03d}': name for index, name in enumerate(added)})
    manifest['publication_status'] = 'VALIDATED'
    atomic_json(manifest_path, manifest)
    return dict(status='COMPLETED', qgis_project=qgz.relative_to(output_dir).as_posix(),
                preview=preview.relative_to(output_dir).as_posix())

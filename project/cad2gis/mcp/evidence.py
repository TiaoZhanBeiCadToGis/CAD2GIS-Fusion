"""Detached review snapshots and read-only, exact object evidence."""
import json
from pathlib import Path
import shutil

from .contracts import ToolError
from .delivery import LAYERS
from .storage import file_digest, verified_artifact


def snapshot_conversion(source_output, source_artifacts, target_output):
    source, target = Path(source_output).resolve(strict=True), Path(target_output)
    if not any(record['relative_path'] == 'conversion_manifest.json' for record in source_artifacts):
        raise ToolError('ARTIFACT_NOT_FOUND', 'Registered conversion manifest required')
    if target.resolve().is_relative_to(source) or source.is_relative_to(target.resolve()):
        raise ToolError('ARTIFACT_INVALID', 'Snapshot must be independent of source output')
    if target.exists() and any(target.iterdir()):
        raise ToolError('ARTIFACT_INVALID', 'Snapshot destination must be empty')
    target.mkdir(parents=True, exist_ok=True)
    for record in source_artifacts:
        origin = verified_artifact(source, record)
        relative = Path(record['relative_path'])
        if relative.is_absolute() or '..' in relative.parts:
            raise ToolError('ARTIFACT_INVALID', 'Snapshot paths must be relative')
        current = source / relative
        while current != source:
            if current.is_symlink() or (hasattr(current, 'is_junction') and current.is_junction()):
                raise ToolError('ARTIFACT_INVALID', 'Snapshot paths cannot contain links')
            current = current.parent
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(origin, destination)
        verified_artifact(target, record)
        verified_artifact(source, record)


def review_summary(output_dir):
    from cad2gis.review.workspace import ReviewWorkspace
    from cad2gis.review.writers import verify_and_load_review
    root = Path(output_dir)
    workspace = ReviewWorkspace.open(root)
    run_id = workspace._current_run_id()
    verify_and_load_review(workspace._run_directory(run_id))
    return workspace.summary(run_id)


def review_findings(output_dir, filters):
    items = review_summary(output_dir)['findings']
    for name in ('status', 'severity', 'rule_id'):
        value = filters.get(name)
        if value is not None:
            items = [item for item in items if item.get(name) == value]
    offset, limit = filters.get('offset', 0), filters.get('limit', 50)
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise ToolError('INVALID_PAGE', 'offset >= 0 and 1 <= limit <= 100 required')
    end = offset + limit
    return dict(items=items[offset:end], total=len(items), offset=offset,
                next_offset=end if end < len(items) else None, trust='source_content')


def feature_evidence(output_dir, layer, selectors):
    import pyogrio
    from cad2gis.review.adapter import _manifest_gpkg_reference
    from .storage import artifact_path
    root = Path(output_dir)
    if layer not in LAYERS:
        raise ToolError('LAYER_NOT_FOUND', layer)
    manifest = json.loads((root / 'conversion_manifest.json').read_text(encoding='utf-8'))
    gpkg = artifact_path(root, _manifest_gpkg_reference(manifest))
    if layer not in {row[0] for row in pyogrio.list_layers(gpkg)}:
        raise ToolError('LAYER_NOT_FOUND', layer)
    frame = pyogrio.read_dataframe(gpkg, layer=layer, fid_as_index=True)
    if selectors.get('feature_id') is not None:
        matches = frame[frame.index == selectors['feature_id']]
    else:
        name, value = ('CODE', selectors['code']) if selectors.get('code') is not None else ('HANDLE', selectors.get('handle'))
        # Some shared-core exports call the original CAD identity SOURCE_HANDLE.
        fields = [field for field in (('HANDLE', 'SOURCE_HANDLE') if name == 'HANDLE' else ('CODE',)) if field in frame]
        mask = frame.index.to_series().map(lambda _: False)
        for field in fields:
            mask |= frame[field].astype(str) == value
        matches = frame[mask]
    if len(matches) == 0:
        raise ToolError('OBJECT_NOT_FOUND', 'No exact object match in this job and layer')
    if len(matches) > 1:
        candidates = [dict(feature_id=int(fid), code=str(row.get('CODE', '')),
                           handle=str(row.get('HANDLE', row.get('SOURCE_HANDLE', ''))))
                      for fid, row in matches.head(20).iterrows()]
        raise ToolError('OBJECT_AMBIGUOUS', json.dumps(dict(total=len(matches), candidates=candidates), ensure_ascii=False),
                        required_information=['Choose a unique handle or task-bound feature_id'])
    fid = int(matches.index[0])
    # GeoDataFrame JSON supplies JSON-safe nulls and scalar conversions.
    feature = json.loads(matches.to_json())['features'][0]
    return dict(layer=layer, feature_id=fid, properties=feature['properties'],
                geometry=feature['geometry'], crs=frame.crs.to_string() if frame.crs else None,
                artifact_sha256=file_digest(gpkg), trust='source_content')


def source_evidence(output_dir, layer, selectors):
    from cad2gis.source_replay import load_bundle, source_handles
    from .storage import artifact_path
    root=Path(output_dir)
    feature=feature_evidence(root,layer,selectors)
    manifest=json.loads((root/'conversion_manifest.json').read_text(encoding='utf-8'))
    try:
        directory=artifact_path(root,'audit/source_evidence/source_index.json').parent
        index=load_bundle(directory,manifest['source']['sha256'].lower())
    except (OSError,ValueError) as exc:
        raise ToolError('SOURCE_EVIDENCE_UNAVAILABLE',str(exc)) from exc
    refs=set(source_handles(feature['properties']));kind=selectors['kind']
    if kind=='source':
        rows=[r for r in index['records'] if r['handle'] in refs]
    elif kind=='dimensions':
        rows=[r for r in json.loads((directory/'dimensions.json').read_text(encoding='utf-8'))['dimensions']
              if r['handle'] in refs or any(c['source_handle'] in refs for c in r['candidates'])]
    else:
        rows=[r for r in json.loads((directory/'lengths.json').read_text(encoding='utf-8'))['features']
              if r['handle']==feature['properties'].get('HANDLE')]
    offset,limit=selectors['offset'],selectors['limit'];end=offset+limit
    return dict(source_sha256=index['source_sha256'],dxf_sha256=index['dxf_sha256'],kind=kind,
        items=rows[offset:end],total=len(rows),offset=offset,next_offset=end if end<len(rows) else None,
        trust='source_content',engineering_approval=False,source_handles=sorted(refs),
        source_crs=index['source_crs'],limitations=index['limitations'])

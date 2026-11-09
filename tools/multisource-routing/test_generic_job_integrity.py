from copy import deepcopy
import json
from pathlib import Path
import pytest
from generic_project_import import write,sha
from generic_project_job import seal_prepared,verify_prepared


def test_prepared_source_identity_and_surface_bytes_cannot_change(tmp_path):
    manifest=dict(project_id='NEW_ABC',manifest_sha256='a'*64,config=dict(allow_shared_boundary_entry=False))
    write(tmp_path/'admission.json',dict(status='ADMITTED_RESEARCH',blocking_reasons=[]))
    write(tmp_path/'design-surfaces.json',dict(layers={},crs='EPSG:32748'))
    seal_prepared(tmp_path,manifest)
    assert verify_prepared(tmp_path,manifest)==tmp_path
    wrong=deepcopy(manifest);wrong['project_id']='OTHER'
    with pytest.raises(ValueError,match='PROJECT_OR_MANIFEST'):verify_prepared(tmp_path,wrong)
    (tmp_path/'design-surfaces.json').write_text('{}','utf8')
    with pytest.raises(ValueError,match='FILES_CHANGED'):verify_prepared(tmp_path,manifest)


def test_prepared_cannot_pin_file_outside_snapshot(tmp_path):
    manifest=dict(project_id='NEW_ABC',manifest_sha256='b'*64,config={})
    folder=tmp_path/'prepared';folder.mkdir();outside=tmp_path/'outside.json';write(outside,{})
    write(folder/'prepared-proof.json',dict(status='PREPARED',surface_model='IMPORTED',project_id=manifest['project_id'],
        survey_manifest_sha256=manifest['manifest_sha256'],files_sha256={'../outside.json':sha(outside)}))
    with pytest.raises(ValueError,match='FILES_CHANGED'):verify_prepared(folder,manifest)


def test_blocked_admission_cannot_be_sealed_as_solvable(tmp_path):
    manifest=dict(project_id='NEW_ABC',manifest_sha256='c'*64,config={})
    write(tmp_path/'admission.json',dict(status='BLOCKED',blocking_reasons=['missing owned roof']))
    seal_prepared(tmp_path,manifest)
    with pytest.raises(ValueError,match='ADMISSION_BLOCKED'):verify_prepared(tmp_path,manifest)

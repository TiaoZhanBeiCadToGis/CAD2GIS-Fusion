"""The importer loads the field register without importing the whole engine."""
import shutil
from pathlib import Path
from generic_project_import import schema_from_runtime


def test_official_schema_supports_the_real_standalone_runtime_loader(tmp_path):
    source=Path(__file__).parent/'engine_overrides/eight_layer_output.py'
    installed=Path.home()/'AppData/Roaming/QGIS/QGIS3/profiles/default/python/plugins/fiberweave/engine/cold_runtime'
    target=tmp_path/'cad2gis/design/eight_layer_output.py';target.parent.mkdir(parents=True)
    shutil.copy2(source,target)
    (tmp_path/'config').mkdir()
    for name in ['layer_fields.json','morocco_template_schema.json','field_truncation_aliases.json']:
        shutil.copy2(installed/'config'/name,tmp_path/'config'/name)
    schema=schema_from_runtime(tmp_path)
    assert sum(map(len,schema.values()))==141
    assert len(schema)==8

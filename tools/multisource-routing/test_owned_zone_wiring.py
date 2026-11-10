"""The final quote must re-enter the owned-asset validator, never the old mosaic."""
import sys
from types import ModuleType

import pytest
from test_design_metric_context import engine


def test_final_service_validation_dispatches_owned_asset_policy(engine, monkeypatch):
    module = engine('design_service_zones')
    target = ModuleType('cad2gis.design.owned_asset_service_zones')
    calls = []
    def recheck(package):
        calls.append(package)
        raise ValueError('OWNED_ASSET_CONSTRAINT_RECHECKED')
    target.validate_owned_asset_service_zones = recheck
    monkeypatch.setitem(sys.modules, target.__name__, target)
    package = dict(design_scope=dict(kind='PROJECT_DISTRIBUTION'),
        service_zone_design=dict(policy='OWNED_ASSET_FOOTPRINT'))
    with pytest.raises(ValueError, match='OWNED_ASSET_CONSTRAINT_RECHECKED'):
        module.validate_service_zones(package)
    assert calls == [package]


def test_whole_replay_uses_complete_frozen_building_faces_and_actual_ownership(tmp_path):
    from types import SimpleNamespace
    from generic_project_import import write
    import generic_project_replay
    from shapely.geometry import box,mapping
    calls=[]
    def build(package, rows, **kwargs):
        calls.append((package, rows, kwargs))
        return dict(package, service_zone_design=dict(policy='OWNED_ASSET_FOOTPRINT')), dict(status='PASS')
    solver=SimpleNamespace(module=lambda name:SimpleNamespace(build_owned_asset_service_zones=build))
    faces=[dict(geometry=mapping(box(10,10,20,20)),properties=dict(CODE='SOURCE_IMB'))]
    boundary=[dict(geometry=mapping(box(0,0,30,30)))]
    project=dict(metric_crs='EPSG:32748',surfaces=dict(crs='EPSG:32748',layers=dict(buildings=faces,design_scope=boundary)))
    model=dict(SOURCE_IMB=dict(pm_code='NEW_PM',units=20,source_pbo_codes=['SOURCE_PBO']))
    write(tmp_path/'buildings.json',model)
    package=dict(service_zone_design=dict(source_refs=['FROZEN_REVIEWED_SCOPE']))
    identity=dict(pbo_source_to_delivery={'SOURCE_PBO':'DELIVERY_PBO'})
    result,audit=generic_project_replay.rebuild_owned_service_zones(package,project,tmp_path,identity,solver=solver)
    assert audit['status']=='PASS'
    assert result['service_zone_design']['policy']=='OWNED_ASSET_FOOTPRINT'
    assert calls[0][1]==faces
    assert calls[0][2]['input_buildings']==model
    assert calls[0][2]['fixed_source_identity']==identity
    assert calls[0][2]['surface_crs']=='EPSG:32748'
    assert calls[0][2]['margin_m']==1.0


@pytest.mark.parametrize('defect',[None,'old_tamper','builder_changes_source','builder_changes_attribute_type'])
def test_zone_update_reseals_only_after_old_guard_and_unchanged_nonzone_contract(tmp_path,defect):
    from copy import deepcopy
    from types import SimpleNamespace
    from shapely.geometry import box,mapping
    from generic_project_import import write
    from generic_project_replay import rebuild_owned_service_zones
    package=dict(layers=dict(SITE=[dict(properties=dict(CODE='PM',FLAG=False),geometry=None)],ZNRO=[],ZPM=[]),
        relationships={'fixed':'same'},association_expectations={'fixed':'same'},
        field_convergence={'geometry_topology_quantity_digest':'old','site':'PM'},quality={},
        service_zone_design={'source_refs':['FROZEN']})
    if defect=='old_tamper':package['layers']['SITE'][0]['properties']['CODE']='TAMPERED'
    calls=[]
    def validate(value):
        calls.append('validate')
        if value['field_convergence']['site']!=value['layers']['SITE'][0]['properties']['CODE']:
            raise ValueError('OLD_PROTECTED_DIGEST')
        return {'status':'PASS'}
    def enrich(value,profile):
        calls.append('enrich')
        assert 'field_convergence'not in value and 'quality'not in value
        out=deepcopy(value);out['field_convergence']={'geometry_topology_quantity_digest':'new','site':'PM'}
        validate(out);return out
    def build(value,rows,**kwargs):
        calls.append('build');out=deepcopy(value);out['layers']['ZPM']=[{'new':'legitimate'}]
        if defect=='builder_changes_source':out['layers']['SITE'][0]['properties']['CODE']='TAMPERED'
        if defect=='builder_changes_attribute_type':out['layers']['SITE'][0]['properties']['FLAG']=0
        out['service_zone_design']={'policy':'OWNED_ASSET_FOOTPRINT'}
        return out,{'status':'PASS'}
    solver=SimpleNamespace(module=lambda name:SimpleNamespace(validate_field_convergence=validate,enrich_design_fields=enrich)
        if name=='design_field_convergence'else SimpleNamespace(build_owned_asset_service_zones=build))
    surface=dict(crs='EPSG:32748',layers=dict(buildings=[],design_scope=[dict(geometry=mapping(box(0,0,10,10)))]))
    project=dict(metric_crs='EPSG:32748',surfaces=surface);write(tmp_path/'buildings.json',{})
    if defect:
        with pytest.raises(ValueError,match='OLD_PROTECTED_DIGEST|NON_ZONE'):
            rebuild_owned_service_zones(package,project,tmp_path,{},solver=solver,profile={})
        assert 'enrich'not in calls
    else:
        out,_=rebuild_owned_service_zones(package,project,tmp_path,{},solver=solver,profile={})
        assert calls==['validate','build','enrich','validate','validate']
        assert out['field_convergence']['geometry_topology_quantity_digest']=='new'
        assert package['field_convergence']['geometry_topology_quantity_digest']=='old'
        assert out['service_zone_update_transaction']['non_zone_geometry_attributes_relationships_unchanged']is True

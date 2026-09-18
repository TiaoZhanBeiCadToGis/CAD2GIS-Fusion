"""Drawing-family reuse must never grant another project's facts."""
from pathlib import Path
import copy
import hashlib
import json
from types import SimpleNamespace

import pytest
from shapely.geometry import Point, LineString, Polygon

from cad2gis.config import AppConfig
from cad2gis.models import CADPrimitive
from cad2gis.profile_layers import detect_family, resolve_parsed_config, validate_family
from cad2gis.profile_layers import bind_profile_crs
from cad2gis.reviewed_profiles import resolve_config


def homepass_evidence():
    primitives = [
        CADPrimitive('area', 'LWPOLYLINE', 'FAT AREA FDT 9', Polygon([(0,0),(20,0),(20,20),(0,20)]), is_closed=True),
        CADPrimitive('fat', 'INSERT', 'FAT DWG', Point(10,10)),
        CADPrimitive('cable', 'LINE', 'FO 24 CORE', LineString([(0,10),(10,10)])),
        CADPrimitive('pole', 'INSERT', 'NEW POLE 7-3', Point(10,10)),
    ]
    annotations = [CADPrimitive('home', 'TEXT', 'Home Number', Point(5,5), text_content='102')]
    return primitives, annotations


def building_evidence():
    return [
        CADPrimitive('building', 'LWPOLYLINE', 'outline', Polygon([(0,0),(4,0),(4,4),(0,4)]), is_closed=True),
        CADPrimitive('pbo', 'INSERT', 'Slimbox', Point(2,2)),
        CADPrimitive('optical', 'LINE', 'MICRO CABLE 12FO', LineString([(0,2),(2,2)])),
    ], [CADPrimitive('imm', 'TEXT', 'text', Point(2,2), text_content='Imm 102')]


@pytest.mark.parametrize('factory,family', [(homepass_evidence,'homepass_fat'),(building_evidence,'building_access')])
def test_complete_evidence_selects_family_without_filename_hash_country(factory, family):
    p,a=factory()
    result=detect_family(p,a)
    assert result['selected_family']==family
    assert result['status']=='MATCHED'
    assert all(group['references'] for group in result['candidates'][0]['evidence'].values())
    assert detect_family(list(reversed(p)),list(reversed(a)))==result


@pytest.mark.parametrize('missing',range(4))
def test_partial_homepass_abstains(missing):
    p,a=homepass_evidence();p.pop(missing)
    assert detect_family(p,a)['selected_family'] is None


def test_mixed_drawing_abstains_and_title_only_is_not_a_family():
    p,a=homepass_evidence();q,b=building_evidence()
    assert detect_family(p+q,a+b)['status']=='AMBIGUOUS'
    assert detect_family([], [CADPrimitive('title','TEXT','FDT STRUCTURE',Point(0,0),text_content='Morocco Indonesia Homepass')])['selected_family'] is None


@pytest.mark.parametrize('factory',[homepass_evidence,building_evidence])
def test_unrelated_label_and_device_regions_cannot_activate_family(factory):
    p,a=factory()
    a[0].geometry=Point(1000000,1000000)
    assert detect_family(p,a)['selected_family'] is None


@pytest.mark.parametrize('path,value', [
    (('telecom_delivery','region_code'),'OTHER'),
    (('telecom_delivery','cable_delivery','root_bindings'),{'X':'FDT-01'}),
    (('telecom_delivery','source_epsg'),4326),
    (('telecom_delivery','class_overrides'),{'X':{}}),
    (('capabilities','homepass_area_service','allow_ordered_open_area_closure'),True),
])
def test_family_rejects_project_facts_even_nested(path,value):
    data={'schema_version':2,'kind':'family','family_id':'homepass_fat','dialect':'indonesia','settings':{}}
    node=data['settings']
    for key in path[:-1]: node=node.setdefault(key,{})
    node[path[-1]]=value
    with pytest.raises(ValueError,match='project fact'):
        validate_family(data)


def test_unseen_explicit_known_recipe_uses_only_evidenced_family(tmp_path):
    source=tmp_path/'Gorontalo.dxf';source.write_text('different project')
    config=AppConfig().load().apply_semantic_profile(Path(__file__).parents[1]/'config/semantic_profiles/gorontalo_dmph.yaml')
    p,a=homepass_evidence()
    resolved=resolve_parsed_config(resolve_config(config,source),source,p,a)
    delivery=resolved.get('telecom_delivery')
    assert delivery.get('region_code') in ('',None)
    assert not delivery.get('cable_delivery',{}).get('root_bindings')
    assert not delivery.get('homepass_code_prefix')
    assert not delivery.get('homepass_allow_ordered_open_area_closure')
    assert resolved.get('capabilities')['homepass_area_service']['area_layers']==['FAT AREA FDT 9']
    assert resolved.get('profile_resolution')['project_facts']['status']=='SOURCE_MISMATCH'
    assert not config.get('telecom_delivery',{}).get('region_code')


def test_explicit_wrong_recipe_cannot_force_family(tmp_path):
    source=tmp_path/'unseen.dxf';source.write_text('x')
    config=AppConfig().load().apply_semantic_profile(Path(__file__).parents[1]/'config/semantic_profiles/aga_alb_tr2.yaml')
    p,a=homepass_evidence()
    effective=resolve_parsed_config(resolve_config(config,source),source,p,a)
    assert effective.get('profile_resolution')['status']=='REQUESTED_FAMILY_CONFLICT'
    assert not effective.get('telecom_delivery').get('region_code')
    assert not effective.get('drawing_profiles')


def test_legacy_unbound_project_profile_rejected_at_run_boundary(tmp_path):
    source=tmp_path/'x.dxf';source.write_text('new')
    profile=tmp_path/'unsafe.yaml';profile.write_text('telecom_delivery:\n  region_code: OLD\n')
    with pytest.raises(ValueError,match='SHA256'):
        resolve_config(AppConfig().load().apply_semantic_profile(profile),source)


def test_project_crs_cannot_override_embedded_source_declaration():
    cfg=AppConfig().load()
    cfg._raw['source_epsg']=4326
    ctx=SimpleNamespace(stats={'crs_detection':{'embedded_geodata':{'epsg':32630}}},source_epsg=32630,target_epsg=4326)
    with pytest.raises(ValueError,match='GEODATA'):
        bind_profile_crs(cfg,ctx)
    assert ctx.source_epsg==32630


def test_known_recipe_reconstructs_previous_effective_configuration():
    # Original drawing identity authorizes its facts; renamed bytes also match.
    root=Path(__file__).parents[1]
    for pattern,factory,filename in [('AGA*',building_evidence,'aga_alb_tr2.yaml'),('APD*',homepass_evidence,'gorontalo_dmph.yaml')]:
        source=next((root/'data/cad_input').glob(pattern))
        cfg=resolve_config(AppConfig().load(),source)
        p,a=factory()
        effective=resolve_parsed_config(cfg,source,p,a)
        trace=effective.get('profile_resolution')
        assert trace['project_facts']['status']=='APPLIED'
        assert trace['project_facts']['source_sha256']==hashlib.sha256(source.read_bytes()).hexdigest().upper()
        assert trace['merge_order']==['core', 'family', 'project_facts']
        assert effective.get('telecom_delivery')['region_code']
        assert cfg.get('telecom_delivery').get('region_code') in ('',None)

"""Object-owned geographic references are evidence, not surveyed positions."""
import importlib.util

import ezdxf
import pytest


def extract(doc, **kwargs):
    assert importlib.util.find_spec('cad2gis.coordinate_anchors') is not None
    from cad2gis.coordinate_anchors import extract_named_coordinate_anchors
    return extract_named_coordinate_anchors(doc, **kwargs)


def add_owner(doc, identifier='EXT.P001', coord='5.468081° , 95.368299°', *, layout=None, coord_tag='COORDINAT'):
    if 'INFO_EVERY_10P' not in doc.blocks:
        doc.blocks.new('INFO_EVERY_10P')
    owner=(layout if layout is not None else doc.modelspace()).add_blockref('INFO_EVERY_10P',(100,200))
    if identifier is not None:
        owner.add_attrib('PLACE',identifier,(110,210))
    if coord is not None:
        owner.add_attrib(coord_tag,coord,(115,215))
    return owner


def test_same_insert_pairs_identifier_and_coordinate_with_full_provenance():
    doc=ezdxf.new()
    owner=add_owner(doc)
    result=extract(doc, source_sha256='a'*64)
    row=result['anchors'][0]
    assert row['identifier']=='EXT.P001'
    assert row['longitude']==pytest.approx(95.368299)
    assert row['latitude']==pytest.approx(5.468081)
    assert row['status']=='SOURCE_GEOGRAPHIC_REFERENCE'
    assert row['geographic_crs'] is None and row['accuracy_verified'] is False
    assert row['native_asset_point'] is None
    assert row['occurrences'][0]['owner_handle']==owner.dxf.handle
    assert {r['tag'] for r in row['occurrences'][0]['attributes']}=={'PLACE','COORDINAT'}
    assert result['source_sha256']=='a'*64


def test_separate_owners_cannot_be_paired_by_nearness():
    doc=ezdxf.new()
    add_owner(doc, coord=None)
    add_owner(doc, identifier=None)
    result=extract(doc)
    assert not result['anchors']
    assert any(r['reason']=='MISSING_IDENTITY' for r in result['rejected'])


def test_multiple_different_identity_attributes_reject_the_owner():
    doc=ezdxf.new()
    owner=add_owner(doc)
    owner.add_attrib('CODE','OTHER.P001',(100,200))
    result=extract(doc)
    assert not result['anchors']
    assert result['rejected'][0]['reason']=='AMBIGUOUS_IDENTITY'


@pytest.mark.parametrize('value', ['5.4°, 95.3°','95.3°, 5.4°'])
def test_range_proves_order_when_only_one_coordinate_can_be_latitude(value):
    doc=ezdxf.new();add_owner(doc,coord=value)
    row=extract(doc)['anchors'][0]
    assert (row['longitude'],row['latitude'])==(95.3,5.4)
    assert row['coordinate_order_basis']=='UNIQUE_GEOGRAPHIC_RANGE'


@pytest.mark.parametrize('value', ['35.4°, 45.3°','95.3°, 96.4°','5.4,95.3','nan°, 95.3°','5°20\'1",95°20\'2"'])
def test_ambiguous_invalid_or_unitless_pairs_are_not_coordinates(value):
    doc=ezdxf.new();add_owner(doc,coord=value)
    assert not extract(doc)['anchors']


def test_explicit_order_tags_and_separate_lat_lon_tags():
    doc=ezdxf.new()
    add_owner(doc,coord='35.4,45.3',coord_tag='LATLON')
    owner=add_owner(doc,identifier='P002',coord=None)
    owner.add_attrib('LATITUDE','-6.1',(0,0))
    owner.add_attrib('LONGITUDE','106.2',(0,0))
    rows={r['identifier']:r for r in extract(doc)['anchors']}
    assert (rows['EXT.P001']['longitude'],rows['EXT.P001']['latitude'])==(45.3,35.4)
    assert (rows['P002']['longitude'],rows['P002']['latitude'])==(106.2,-6.1)


def test_explicit_lat_lon_text_labels_resolve_ambiguous_ranges():
    doc=ezdxf.new();add_owner(doc,coord='LAT:35.4, LON:45.3')
    assert extract(doc)['anchors'][0]['longitude']==45.3


def test_explicit_order_cannot_be_overridden_to_make_out_of_range_latitude_fit():
    doc=ezdxf.new();add_owner(doc,coord='95.3,5.4',coord_tag='LATLON')
    assert not extract(doc)['anchors']


def test_repeated_model_and_paper_references_merge_without_losing_occurrences():
    doc=ezdxf.new()
    add_owner(doc)
    add_owner(doc,layout=doc.layout())
    result=extract(doc)
    assert len(result['anchors'])==1
    assert len(result['anchors'][0]['occurrences'])==2


def test_same_identifier_with_conflicting_coordinates_is_not_silently_resolved():
    doc=ezdxf.new();add_owner(doc);add_owner(doc,coord='5.5°,95.4°')
    result=extract(doc)
    assert not result['anchors']
    assert result['conflicts'][0]['reason']=='IDENTIFIER_COORDINATE_CONFLICT'
    assert len(result['conflicts'][0]['candidates'])==2


def test_unused_block_and_standalone_nearby_text_do_not_create_anchors():
    doc=ezdxf.new()
    unused=doc.blocks.new('UNUSED')
    add_owner(doc,layout=unused)
    doc.modelspace().add_text('EXT.P001').dxf.insert=(100,200)
    doc.modelspace().add_text('5.4°,95.3°').dxf.insert=(100,201)
    assert not extract(doc)['anchors']


def test_hash_is_explicitly_caller_bound_and_bad_hash_is_rejected():
    doc=ezdxf.new();add_owner(doc)
    result=extract(doc)
    assert result['source_sha256'] is None
    assert result['binding_status']=='CALLER_SOURCE_HASH_REQUIRED'
    assert result['automatic_transform_allowed'] is False
    with pytest.raises(ValueError,match='SHA256'):
        extract(doc,source_sha256='filename.dwg')


def test_nested_owner_retains_insert_chain_and_world_annotation_position():
    doc=ezdxf.new();outer=doc.blocks.new('OUTER');inner=add_owner(doc,layout=outer)
    insert=doc.modelspace().add_blockref('OUTER',(1000,2000))
    row=extract(doc)['anchors'][0]['occurrences'][0]
    assert row['insert_chain']==[insert.dxf.handle]
    assert row['owner_handle']==inner.dxf.handle
    assert row['owner_insert_point']==pytest.approx([1100,2200])


def test_slack_callout_distinguishes_place_from_explicit_cable_label():
    doc=ezdxf.new();owner=add_owner(doc)
    owner.add_attrib('ID','Slack Cable 24C.A-01',(0,0))
    owner.add_attrib('SLACK','20',(0,0))
    row=extract(doc)['anchors'][0]
    assert row['identifier']=='EXT.P001'
    resolution=row['occurrences'][0]['identity_resolution']
    assert resolution['rule']=='PLACE_IN_EXPLICIT_SLACK_CABLE_CALLOUT'
    assert resolution['non_anchor_identities'][0]['text']=='Slack Cable 24C.A-01'


def test_slack_field_does_not_hide_an_actual_conflicting_identity():
    doc=ezdxf.new();owner=add_owner(doc)
    owner.add_attrib('ID','OTHER.P002',(0,0))
    owner.add_attrib('SLACK','20',(0,0))
    assert not extract(doc)['anchors']

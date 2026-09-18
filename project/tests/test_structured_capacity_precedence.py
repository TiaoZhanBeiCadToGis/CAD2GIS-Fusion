import pytest
from shapely.geometry import Point
from cad2gis.models import CADPrimitive, RuleMatch, SemanticResult
from cad2gis.semantic_mapper import _fill_technical_fields


def extract(attrs, initial=None):
    primitive=CADPrimitive('fat','INSERT','FAT DWG',Point(0,0),block_name='FAT 16FO',block_attrs=attrs)
    result=SemanticResult('fat','BOITE','4103011',attributes=initial or {})
    _fill_technical_fields(result,primitive,RuleMatch())
    return result


@pytest.mark.parametrize('name',['CAPACITE','CAPACITY'])
def test_numeric_canonical_capacity_outranks_name_and_configured_guess(name):
    result=extract({'att_'+name:'32'},{'CAPACITE':16,'CAPACITY_SOURCE':'CAD_LAYER'})
    assert result.attributes['CAPACITE']==32
    assert result.attributes['CAPACITY_SOURCE']=='BLOCK_ATTRIBUTE_TAG'


@pytest.mark.parametrize('attrs',[
    {'att_CAPACITE':'32','att_CAPACITY':'16'},
    {'att_CAPACITE':'unknown'},
    {'att_CAPACITE':'-1'},
])
def test_conflicting_or_invalid_source_capacity_does_not_fall_back_to_block_name(attrs):
    result=extract(attrs)
    assert not result.attributes.get('CAPACITE')
    assert result.review_required
    assert result.attributes['CAPACITY_STATUS']=='SOURCE_ATTRIBUTE_CONFLICT'


def test_explicit_boite_capacity_receives_auditable_strict_ledger():
    from cad2gis.field_evidence import backfill_audited_strict_field_evidence, evidence_for
    from cad2gis.models import GISFeature
    result=extract({'att_CAPACITE':'32'})
    feature=GISFeature('fat','Point','4103011',geometry=Point(0,0),fixed_props=result.attributes)
    backfill_audited_strict_field_evidence([feature])
    assert evidence_for(feature,'CAPACITE').value==32
    assert evidence_for(feature,'CAPACITE').evidence_level=='SOURCE_STRICT'


def test_reviewed_defaults_cannot_resolve_conflicting_source_attributes():
    from cad2gis.network_postprocessor import link_boites_to_pole_supports
    from cad2gis.models import GISFeature
    result=extract({'att_CAPACITE':'32','att_CAPACITY':'16'})
    feature=GISFeature('fat','Point','4103011',geometry=Point(0,0),fixed_props={**result.attributes,'TYPE':'FAT'})
    link_boites_to_pole_supports([feature],require_fat_pole_colocation=True,
        reviewed_fat_defaults={'CAPACITE':16,'decision_source':'REVIEW'})
    assert not feature.fixed_props.get('CAPACITE')

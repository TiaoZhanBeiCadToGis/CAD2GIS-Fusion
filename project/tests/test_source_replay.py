import json
import ezdxf
import pytest
from cad2gis.source_replay import write_bundle,load_bundle,replay,source_handles


def test_source_hash_layout_and_nested_occurrences(tmp_path):
    doc=ezdxf.new();doc.units=6
    block=doc.blocks.new('SYMBOL');text=block.add_text('evidence only')
    first=doc.modelspace().add_blockref('SYMBOL',(0,0));doc.modelspace().add_blockref('SYMBOL',(20,0))
    line=doc.modelspace().add_line((0,0),(10,0));doc.layouts.new('Legend').add_text('legend')
    source=tmp_path/'source.dxf';doc.saveas(source)
    index=write_bundle(source,source,tmp_path/'bundle',source_crs=3857)
    hits=[r for r in index['records'] if r['handle']==text.dxf.handle]
    assert len(hits)==2 and len({r['occurrence_id'] for r in hits})==2
    assert all(r['coordinate_frame']=='BLOCK_DEFINITION' for r in hits)
    result=replay(tmp_path/'bundle',[line.dxf.handle],expected_source_sha256=index['source_sha256'],output_dir=tmp_path/'replay')
    assert result['context_entity_count'] and (tmp_path/'replay/source.svg').is_file()
    assert not result['missing_handles']
    with pytest.raises(ValueError,match='different'):load_bundle(tmp_path/'bundle','f'*64)
    index['records'][0]['layer']='edited'
    (tmp_path/'bundle/source_index.json').write_text(json.dumps(index),encoding='utf-8')
    with pytest.raises(ValueError,match='modified'):load_bundle(tmp_path/'bundle',index['source_sha256'])


def test_no_generated_handle_suffix_guessing():
    assert source_handles({'HANDLE':'IMB-HOMEPASS-11187'})==[]
    assert source_handles({'HANDLE':'IMB-HOMEPASS-11187','SOURCE_HANDLE':'11187'})==['11187']


def test_dimension_evidence_cannot_drift_from_bundle(tmp_path):
    doc=ezdxf.new();source=tmp_path/'drawing.dxf';doc.saveas(source)
    directory=tmp_path/'bundle';index=write_bundle(source,source,directory,source_crs=3857)
    assert load_bundle(directory,index['source_sha256'])['dimensions_sha256']
    (directory/'dimensions.json').write_text('{}',encoding='utf-8')
    with pytest.raises(ValueError,match='Dimension evidence was modified'):
        load_bundle(directory,index['source_sha256'])

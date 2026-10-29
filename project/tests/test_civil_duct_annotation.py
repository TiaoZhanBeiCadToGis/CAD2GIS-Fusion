import pytest
from cad2gis.annotation_processor import classify_annotation


@pytest.mark.parametrize('text',['DN400','3孔PVC110','12孔BD100','DE315','HDPE110'])
def test_pipe_specification_does_not_become_asset_code(text):
    _, fields=classify_annotation(text)
    assert 'CODE' not in fields


def test_real_identifier_after_diameter_is_still_available():
    assert classify_annotation('DN400 MH123')[1]['CODE']=='MH123'
    assert classify_annotation('PBO-123')[1]['CODE']=='PBO-123'

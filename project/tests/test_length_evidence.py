from types import SimpleNamespace
import ezdxf
from shapely.geometry import LineString
from cad2gis.length_evidence import extract_dimensions,feature_lengths


def drawing():
    doc=ezdxf.new();doc.units=6;m=doc.modelspace()
    line=m.add_line((0,0),(20,0))
    for start,end in [(0,10),(10,20)]:m.add_aligned_dim((start,0),(end,0),distance=2).render()
    return doc,line


def test_dimensions_do_not_duplicate_parent_total_over_children():
    doc,line=drawing();dims=extract_dimensions(doc)
    assert dims['status_counts']=={'UNIQUE_SOURCE_PATH':2}
    features=[SimpleNamespace(handle='CHILD'+str(i),fixed_props={'SOURCE_CABLE_HANDLES':'["'+line.dxf.handle+'"]'},
        geometry=LineString([(i*10,0),((i+1)*10,0)])) for i in range(2)]
    result=feature_lengths(features,dims,source_crs=3857,target_crs=3857)
    assert [r['annotated_total'] for r in result['features']]==[10,10]
    assert all(r['annotation_status']=='UNIQUE_SPANS_FULL_COVERAGE' for r in result['features'])
    assert not result['business_lengths_modified']


def test_parallel_coincidence_and_override_remain_review():
    doc,line=drawing();doc.modelspace().add_line((0,0),(20,0))
    assert extract_dimensions(doc)['status_counts']=={'AMBIGUOUS_SOURCE_PATH':2}
    doc,line=drawing();dim=doc.modelspace().query('DIMENSION')[0];dim.dxf.text='999'
    dims=extract_dimensions(doc)
    feature=SimpleNamespace(handle=line.dxf.handle,fixed_props={},geometry=LineString([(0,0),(20,0)]))
    row=feature_lengths([feature],dims,source_crs=3857,target_crs=3857)['features'][0]
    assert row['annotation_status']=='DISPLAY_OR_OVERRIDE_REVIEW' and row['annotated_total'] is None


def test_invalid_geographic_coordinates_remain_unavailable_not_nan():
    import json
    doc,line=drawing();dimensions=extract_dimensions(doc)
    feature=SimpleNamespace(handle=line.dxf.handle,fixed_props={},geometry=LineString([(100,95),(101,96)]))
    result=feature_lengths([feature],dimensions,source_crs=4326,target_crs=4326)
    assert result['features'][0]['geodesic_m'] is None
    assert result['features'][0]['geodesic_status']=='UNAVAILABLE_INVALID_GEOGRAPHIC_COORDINATES'
    json.dumps(result,allow_nan=False)


def test_rendered_label_rounding_is_separate_from_dimension_geometry():
    doc=ezdxf.new();m=doc.modelspace();line=m.add_line((0,0),(12.4,0))
    m.add_aligned_dim((0,0),(12.4,0),distance=2,override={'dimdec':0,'dimpost':'<>m'}).render()
    dimensions=extract_dimensions(doc)
    feature=SimpleNamespace(handle=line.dxf.handle,fixed_props={},geometry=LineString([(0,0),(12.4,0)]))
    row=feature_lengths([feature],dimensions,source_crs=3857,target_crs=3857)['features'][0]
    assert row['dimensions'][0]['rendered_text']==['12m']
    assert row['dimensions'][0]['display_unrounded_number']==12.4
    assert row['annotated_total']==12.4
    assert row['annotated_total_basis']=='UNROUNDED_DIMENSION_GEOMETRY_NOT_RENDERED_LABEL_SUM'

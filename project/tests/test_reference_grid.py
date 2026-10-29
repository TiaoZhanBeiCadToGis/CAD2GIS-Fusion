import ezdxf
from shapely.geometry import LineString
from cad2gis.reference_grid import reference_frames, locate_reference_grids
from cad2gis.models import GISFeature


def test_empty_xref_still_preserves_its_explicit_frame_without_crs_claim():
    d=ezdxf.new();d.add_xref_def('survey.dwg','survey')
    e=d.modelspace().add_blockref('survey',(10,20),dxfattribs={'rotation':90})
    r=reference_frames(d)[0]
    assert r['handle']==e.dxf.handle and not r['content_present'] and r['source_epsg'] is None
    a,b,c,f,x,y=r['cad_to_reference_matrix']
    assert abs(a*10+b*20+x)<1e-8 and abs(c*10+f*20+y)<1e-8


def test_confirmed_epsg_never_uses_reference_grid_guess():
    r=locate_reference_grids([],[],{},source_epsg=4547)
    assert r['status']=='SOURCE_EPSG_TAKES_PRIORITY' and not r['candidates']


def test_grid_candidates_require_area_and_preserve_ambiguous_datums():
    f=GISFeature('pipe','管道','4204011',geometry=LineString([(368700,3184000),(368800,3184100)]))
    frame={'cad_to_reference_matrix':[1,0,0,1,0,0],'handle':'xref','content_present':False}
    area={'status':'AREA_IDENTIFIED','matches':[{'id':'place','bbox_wgs84':[106.54,28.66,106.74,28.84]}]}
    assert not locate_reference_grids([f],[frame],{})['candidates']
    r=locate_reference_grids([f],[frame],area)
    assert r['candidates'] and 4545 in {x['candidate_epsg'] for x in r['candidates']}
    assert not r['source_epsg_inferred'] and not r['formal_geometry_modified']
    assert all(not x['datum_confirmed'] for x in r['candidates'])

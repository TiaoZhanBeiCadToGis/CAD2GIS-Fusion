from shapely.geometry import LineString
from cad2gis.models import CADPrimitive
from cad2gis import spatial_zone


def test_multiple_whitespace_candidates_visit_each_line_at_most_once(monkeypatch):
    prims=[]
    for band, y in enumerate([0,100,250,500]):
        prims.extend(CADPrimitive(f'{band}-{i}', 'LINE', 'physical',
            LineString([(i,y+i*.01),(i+1,y+i*.01)])) for i in range(15))
    original=spatial_zone._is_ortho_line
    visited=[]
    def counted(g):
        visited.append(id(g))
        return original(g)
    monkeypatch.setattr(spatial_zone,'_is_ortho_line',counted)
    report=spatial_zone.detect_stacked_schematic_zone(prims)
    assert report['detected'] and report['method']=='whitespace_plus_orthogonality'
    assert 250 < report['cut_y'] < 500
    assert len(visited)==len(prims)==len(set(visited))

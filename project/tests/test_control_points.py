from copy import deepcopy
import pytest
from shapely.geometry import Point, LineString
from cad2gis.control_points import fit_control_points, calibrate_geometries, verify_report


def points():
    return [dict(id=str(i),source_x=x,source_y=y,target_x=500000+1.02*x-.02*y,
                 target_y=100000+.02*x+1.02*y,role='control' if i<4 else 'check',evidence='independent survey '+str(i))
            for i,(x,y) in enumerate([(0,0),(100,0),(100,100),(0,100),(25,25),(75,75)])]


def fit(rows=None,method='similarity'):
    return fit_control_points(points() if rows is None else rows,source_crs='LOCAL',target_crs='EPSG:32651',tolerance_m=.05,method=method)


@pytest.mark.parametrize('method',['similarity','affine'])
def test_independent_fit_and_bounded_application(method):
    report=fit(method=method)
    assert report['status']=='VALIDATED_AT_CHECK_POINTS'
    assert report['check_statistics']['max_m']<1e-8
    assert not report['engineering_approval']
    result=calibrate_geometries([Point(25,25)],report)
    assert result[0].x==pytest.approx(500025)
    with pytest.raises(ValueError,match='extrapolation'):
        calibrate_geometries([Point(25,25),Point(101,20)],report)


def test_checks_do_not_train_or_silently_disappear():
    original=fit(); rows=points(); rows[-1]['target_x']+=2
    failed=fit(rows)
    assert original['parameters']==failed['parameters']
    assert failed['status']=='FAILED_TOLERANCE'
    with pytest.raises(ValueError,match='independently'):calibrate_geometries([Point(1,1)],failed)
    assert fit(points()[:4])['status']=='REVIEW_REQUIRED'
    assert fit([])['status']=='PENDING_CONTROL_POINTS'


def test_degeneracy_duplicates_units_and_tampering():
    rows=points();rows[-1]['source_x']=rows[0]['source_x'];rows[-1]['source_y']=rows[0]['source_y']
    with pytest.raises(ValueError,match='Duplicate'):fit(rows)
    rows=points()
    for r in rows:r['source_y']=r['source_x']
    with pytest.raises(ValueError):fit(rows,method='affine')
    with pytest.raises(ValueError,match='metres'):
        fit_control_points(points(),source_crs='LOCAL',target_crs=4326,tolerance_m=.1)
    report=fit();report['parameters']['matrix'][0][0]+=1
    with pytest.raises(ValueError,match='modified'):verify_report(report)

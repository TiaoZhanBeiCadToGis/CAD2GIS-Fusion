import pytest
from cad2gis.registration_review import review_controls
from cad2gis.conversion_manifest import _relative_artifacts


def rows(check_error=0):
    points=[(0,0),(10,0),(0,10),(5,5),(8,9)]
    return [dict(id=str(i),role='control' if i<3 else 'check',source_sha256='abc',
                 source_x=x,source_y=y,target_x=500000+x+(check_error if i==4 else 0),target_y=3000000+y)
            for i,(x,y) in enumerate(points)]


def test_independent_checks_are_not_fit_residuals():
    report=review_controls(rows(3),'abc','EPSG:32648',1)
    assert report['control_rmse_m']<1e-6
    assert report['max_check_error_m']==pytest.approx(3)
    assert report['status']=='CHECKS_FAILED'
    assert not report['applied_to_delivery'] and not report['engineering_approval']


def test_good_check_is_not_engineering_approval():
    report=review_controls(rows(),'abc','EPSG:32648',1)
    assert report['status']=='CHECKS_WITHIN_TOLERANCE_REVIEW_REQUIRED'
    assert not report['engineering_approval']


@pytest.mark.parametrize('fault',['source','reused','collinear','missing','geographic'])
def test_invalid_evidence_rejected(fault):
    data=rows();crs='EPSG:32648'
    if fault=='source':data[0]['source_sha256']='wrong'
    if fault=='reused':data[-1].update(source_x=0,source_y=0)
    if fault=='collinear':data[2].update(source_x=20,source_y=0)
    if fault=='missing':data.pop()
    if fault=='geographic':crs='EPSG:4326'
    with pytest.raises(ValueError):review_controls(data,'abc',crs,1)


@pytest.mark.parametrize('path',['../outside','audit/../../outside','C:\\temp\\x','/tmp/x','..\\outside'])
def test_manifest_cannot_escape_delivery(path):
    with pytest.raises(ValueError):_relative_artifacts({'bad':path})

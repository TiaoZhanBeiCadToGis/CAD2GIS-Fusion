import pytest


@pytest.mark.parametrize('name', [
    'ReviewService', 'ReviewError', 'CandidatePackage',
    'write_candidate_package', 'load_candidate_package', 'summarize_design_metrics',
    'DesignVersion', 'DesignVersionError', 'create_design_version',
    'load_design_version',
])
def test_integrated_design_services_are_available_from_stable_public_api(name):
    import cad2gis.design as design
    assert name in design.__all__
    assert callable(getattr(design, name))

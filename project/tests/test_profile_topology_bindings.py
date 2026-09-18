from shapely.geometry import Point
from cad2gis.models import GISFeature
from cad2gis.topology_tree import apply_dmph_tree_constraints


def test_matching_numbers_are_not_a_root_binding():
    root=GISFeature('fdt','Point','4102011',geometry=Point(0,0),fixed_props={'TYPE':'FDT','CODE':'FDT-01','TOPOLOGY_LAYOUTS':'FDT-01 TOPOLOGY'})
    leaf=GISFeature('fat','Point','4103011',geometry=Point(1,0),fixed_props={'TYPE':'FAT','CODE':'DMPH-1.010.A01','TOPOLOGY_LAYOUTS':'FDT-01 TOPOLOGY'})
    report=apply_dmph_tree_constraints([root,leaf])
    assert not root.fixed_props.get('TOPOLOGY_TREE_ROOT')
    assert leaf.fixed_props['TOPOLOGY_TREE_ROOT']=='DMPH-1.010'
    assert not report['layout_tree_roots']


def test_reviewed_binding_does_not_require_matching_family_numbers():
    root=GISFeature('fdt','Point','4102011',geometry=Point(0,0),fixed_props={'TYPE':'FDT','CODE':'FDT-09','TOPOLOGY_LAYOUTS':'FDT-09 TOPOLOGY'})
    leaf=GISFeature('fat','Point','4103011',geometry=Point(1,0),fixed_props={'TYPE':'FAT','CODE':'DMPH-1.010.A01','TOPOLOGY_LAYOUTS':'FDT-09 TOPOLOGY'})
    apply_dmph_tree_constraints([root,leaf],root_bindings={'DMPH-1.010':'FDT-09'})
    assert root.fixed_props['TOPOLOGY_TREE_ROOT']=='DMPH-1.010'

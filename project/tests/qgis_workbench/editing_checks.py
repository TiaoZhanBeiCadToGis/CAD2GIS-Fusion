"""Native QGIS acceptance: real converted data -> editable GPKG -> reopened data.

Run with python-qgis-ltr.bat, passing a conversion QGZ and a fresh output folder.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

from qgis.core import QgsApplication, QgsGeometry, QgsProject, QgsVectorLayer


def run(source, output):
    from qgis_plugin.cad2gis_design.workbench.delivery import read_delivery
    module = 'qgis_plugin.cad2gis_design.workbench.editing'
    assert importlib.util.find_spec(module), '缺少真实图元编辑及持久化实现'
    from qgis_plugin.cad2gis_design.workbench.editing import (
        EditSession, create_working_copy, read_working_delivery,
    )
    project = QgsProject.instance()
    assert project.read(str(source))
    delivery = read_delivery(project)
    original = {Path(l.source().split('|')[0]) for l in delivery['layers']}
    hashes = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in original}
    count = len(delivery['records'])
    created = create_working_copy(project, delivery, output)
    work = read_working_delivery(project)
    assert len(work['records']) == count
    assert set(work['records']) == set(delivery['records']), '复制后稳定身份必须保持'
    assert len(work['layers']) == 8
    assert all(l.providerType() == 'ogr' for l in work['layers'])
    session = EditSession(project)
    layer = session.begin('PTECH')
    point = next(l for l in work['layers'] if l.featureCount()).getFeatures().__next__().geometry().centroid().asPoint()
    geom = QgsGeometry.fromWkt(f'POINT ({point.x()+4} {point.y()+4})')
    before = layer.featureCount()
    fid = session.add_geometry(geom, prefix='FW')
    feature = layer.getFeature(fid)
    ref, code = str(feature['fw_uuid']), str(feature['CODE'])
    assert ref and code.startswith('FW-PTECH-')
    assert feature['fw_origin'] == 'MANUAL' and feature['fw_status'] == 'DRAFT'
    assert layer.featureCount() == before + 1
    layer.undoStack().undo()
    assert layer.featureCount() == before
    layer.undoStack().redo()
    assert layer.featureCount() == before + 1
    session.change_attributes(fid, {'CODE': 'FW-PTECH-EDITED'})
    assert layer.getFeature(fid)['CODE'] == 'FW-PTECH-EDITED'
    try:
        session.change_attributes(fid, {'fw_uuid': 'altered'})
        raise AssertionError('身份字段不应可改')
    except ValueError:
        pass
    duplicate = session.add_geometry(geom, prefix='FW')
    other_code = layer.getFeature(duplicate)['CODE']
    try:
        session.change_attributes(fid, {'CODE': other_code})
        raise AssertionError('重复编号应被拒绝')
    except ValueError:
        pass
    session.delete([duplicate])
    moved = QgsGeometry.fromWkt(f'POINT ({point.x()+8} {point.y()+8})')
    session.change_geometry(fid, moved)
    assert layer.getFeature(fid).geometry().isGeosEqual(moved)
    session.delete([fid])
    assert layer.featureCount() == before
    layer.undoStack().undo()
    assert layer.featureCount() == before + 1
    session.save()
    fresh = QgsVectorLayer(layer.source(), 'reopened', 'ogr')
    saved = next(f for f in fresh.getFeatures() if f['fw_uuid'] == ref)
    assert saved['CODE'] == 'FW-PTECH-EDITED'
    assert saved.geometry().isGeosEqual(moved)
    del fresh
    session.begin('PTECH')
    session.add_geometry(geom, prefix='FW')
    session.rollback()
    assert layer.featureCount() == before + 1

    line = session.begin('INFRASTRUCTURE')
    line_count = line.featureCount()
    new_line = QgsGeometry.fromWkt(
        f'LINESTRING ({point.x()} {point.y()}, {point.x()+8} {point.y()+8})')
    session.add_geometry(new_line)
    try:
        session.add_geometry(QgsGeometry.fromWkt(
            f'LINESTRING ({point.x()} {point.y()}, {point.x()} {point.y()})'))
        raise AssertionError('零长度线必须拒绝')
    except ValueError:
        pass
    session.save()
    assert line.featureCount() == line_count + 1
    polygon = session.begin('ZPM')
    session.add_geometry(QgsGeometry.fromWkt(
        f'POLYGON (({point.x()} {point.y()}, {point.x()+10} {point.y()}, '
        f'{point.x()+10} {point.y()+10}, {point.x()} {point.y()}))'))
    session.rollback()
    # Saving must enforce identity even after edits from QGIS native tools.
    layer = session.begin('PTECH')
    saved = next(f for f in layer.getFeatures() if f['fw_uuid'] == ref)
    layer.changeAttributeValue(saved.id(), layer.fields().indexFromName('CODE'), '')
    try:
        session.save()
        raise AssertionError('原生编辑绕过面板的空 CODE 必须阻断保存')
    except ValueError:
        pass
    assert layer.isEditable(), '校验失败必须保留未保存编辑'
    assert not layer.commitChanges(), 'QGIS 原生保存也必须拒绝空编号'
    assert layer.isEditable(), '原生保存失败必须保留编辑缓冲'
    session.rollback()
    layer = session.begin('PTECH')
    saved = next(f for f in layer.getFeatures() if f['fw_uuid'] == ref)
    layer.changeAttributeValue(saved.id(), layer.fields().indexFromName('fw_uuid'), 'ffffffff-ffff-ffff-ffff-ffffffffffff')
    assert not layer.commitChanges(), '数据提供器必须拒绝原生保存篡改 UUID'
    session.rollback()
    destination = session.begin('BOITE')
    copied = session.add_geometry(geom)
    destination.changeAttributeValue(copied, destination.fields().indexFromName('fw_uuid'), ref)
    try:
        session.save()
        raise AssertionError('必须拒绝跨图层重复 UUID')
    except ValueError:
        pass
    assert not destination.commitChanges(), '原生跨图层复制也不能重复 UUID'
    session.rollback()
    destination = session.begin('BOITE')
    destination.deleteAttribute(destination.fields().indexFromName('HANDLE'))
    try:
        session.save()
        raise AssertionError('不能删除来源字段')
    except ValueError:
        pass
    session.rollback()
    assert project.write(str(created['project']))
    session.dispose()
    project.clear()
    assert project.read(str(created['project']))
    reopened = read_working_delivery(project)
    assert len(reopened['records']) == count + 2
    assert reopened['records'][ref]['code'] == 'FW-PTECH-EDITED'
    assert reopened['fingerprint'] != work['fingerprint']
    assert reopened['working'] and reopened['map_allowed']
    assert all(hashlib.sha256(p.read_bytes()).hexdigest() == h for p, h in hashes.items())
    return {'status': 'PASS', 'source_objects': count, 'reopened_objects': count + 2,
            'project': str(created['project']), 'gpkg': str(created['gpkg']),
            'checks': ['copy provenance and identity', 'real point/line/polygon editing',
                       'undo/redo', 'attribute and geometry edits', 'delete/undo',
                       'duplicate code and identity protection', 'zero length rejection',
                       'native saves reject empty codes and identity tampering', 'cross-layer UUID uniqueness',
                       'source schema protection', 'rollback', 'disk reload',
                       'project reopen', 'source files unchanged']}


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    app = QgsApplication([], False)
    app.initQgis()
    result = run(Path(sys.argv[1]), Path(sys.argv[2]))
    Path(sys.argv[2], 'native-report.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))

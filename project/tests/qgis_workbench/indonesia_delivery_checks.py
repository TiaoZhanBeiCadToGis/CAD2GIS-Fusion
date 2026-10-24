"""Read the actual 971-object delivery and edit only an isolated working copy."""
import hashlib
import json
from pathlib import Path
import sys

from qgis.core import (QgsApplication, QgsCoordinateReferenceSystem,
                      QgsCoordinateTransform, QgsGeometry, QgsPointXY, QgsProject)

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from qgis_plugin.cad2gis_design.workbench.delivery import read_delivery
from qgis_plugin.cad2gis_design.workbench.editing import (
    EditSession,create_working_copy,read_working_delivery)


def file_hashes(root):
    return {str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file()}


def issue_evidence(project, snapshot, network):
    from shapely.geometry import shape
    rows = {row['id']: row for row in snapshot['objects']}
    zones = [row for row in rows.values() if row['role'] == 'ZPM']
    transform = QgsCoordinateTransform(QgsCoordinateReferenceSystem(snapshot['crs']),
                                      QgsCoordinateReferenceSystem('EPSG:4326'), project)
    evidence = []
    for issue in network['issues']:
        row = rows[issue['object_id']]
        props = row['properties']
        point = shape(row['geometry']).representative_point()
        lonlat = transform.transform(QgsPointXY(point.x, point.y))
        zone_distances = []
        for zone in zones:
            polygon = shape(zone['geometry'])
            zone_distances.append({'object_id': zone['id'], 'code': zone['code'],
                'handle': zone['properties'].get('HANDLE'), 'covers': polygon.covers(point),
                'boundary_distance_m': round(polygon.boundary.distance(point), 6),
                'distance_m': round(polygon.distance(point), 6)})
        evidence.append({'raw_issue': issue, 'object_id': row['id'], 'role': row['role'],
            'code': props.get('CODE'), 'handle': props.get('HANDLE'),
            'source_label': props.get('SOURCE_PREMISE_LABEL'), 'service_bpe': props.get('BPE_CODE'),
            'commune': props.get('COMMUNE'), 'human_verification_status': props.get('HUMAN_VERIFICATION_STATUS'),
            'location_wgs84': [lonlat.x(), lonlat.y()],
            'zpm_distances': sorted(zone_distances, key=lambda zone: zone['distance_m'])})
    return {'metric_crs': snapshot['crs'], 'geometry_state': 'unaltered source working copy',
        'connectivity_meaning': 'Logical reachability includes BPE_CODE SERVICE relations; this is not surveyed fibre continuity or actual customer activation.',
        'summary': network['summary'], 'issues': evidence}


def run(source,output,with_network=False):
    root=source.parent.parent
    before=file_hashes(root)
    project=QgsProject.instance()
    assert project.read(str(source))
    delivery=read_delivery(project)
    assert len(delivery['records'])==971
    unknown={ref:r for ref,r in delivery['records'].items() if r['role']=='IMB' and r['fields']['CODE'] is None}
    assert len(unknown)==3
    assert len({r['handle'] for r in unknown.values()})==3
    target=next(r for r in delivery['records'].values() if r['fields']['CODE']=='DMPH-2.011.B03')
    assert target['fields']['COMMENT'].endswith('not surveyed per asset')
    created=create_working_copy(project,delivery,output)
    working=read_working_delivery(project)
    assert set(working['records'])==set(delivery['records'])
    assert all(working['records'][ref]['fields']['CODE'] is None for ref in unknown)
    assert working['records'][target['object_id']]['fields']['COMMENT'] == target['fields']['COMMENT']
    if with_network:
        from qgis_plugin.cad2gis_design.workbench.network import capture
        from cad2gis.design.live_network import build_network
        source_snapshot = capture(project)
        source_network = build_network(source_snapshot)
        evidence = issue_evidence(project, source_snapshot, source_network)
        (output/'network-issues.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding='utf-8')
    session=EditSession(project)
    layer=session.begin('IMB')
    ref=next(iter(unknown))
    feature=next(f for f in layer.getFeatures() if f['fw_uuid']==ref)
    original=QgsGeometry(feature.geometry())
    moved=QgsGeometry(original)
    assert moved.translate(.000001,.000001)==0
    session.change_geometry(feature.id(),moved)
    layer.undoStack().undo()
    assert layer.getFeature(feature.id()).geometry().isGeosEqual(original)
    layer.undoStack().redo()
    assert layer.getFeature(feature.id()).geometry().isGeosEqual(moved)
    session.save()
    layer=session.begin('IMB')
    layer.changeAttributeValue(feature.id(),layer.fields().indexFromName('fw_uuid'),'ffffffff-ffff-ffff-ffff-ffffffffffff')
    assert not layer.commitChanges(),'native save must reject UUID mutation'
    session.rollback()
    layer=session.begin('IMB')
    layer.changeAttributeValue(feature.id(),layer.fields().indexFromName('CODE'),'')
    assert not layer.commitChanges(),'NULL-to-empty is not an unchanged inherited CODE'
    session.rollback()
    layer=session.begin('IMB')
    added=session.add_geometry(original)
    layer.changeAttributeValue(added,layer.fields().indexFromName('CODE'),None)
    assert not layer.commitChanges(),'new manually drawn features require CODE'
    session.rollback()
    session.dispose()
    project.clear()
    assert project.read(str(created['project']))
    reopened=read_working_delivery(project)
    assert len(reopened['records'])==971
    assert set(reopened['records'])==set(delivery['records'])
    assert all(reopened['records'][key]['fields']['CODE'] is None for key in unknown)
    assert reopened['records'][target['object_id']]['fields']['COMMENT'] == target['fields']['COMMENT']
    layer,fid=reopened['index'][ref]
    assert layer.getFeature(fid).geometry().isGeosEqual(moved)
    result={'status':'PASS','objects':971,'unknown_codes_preserved':3,'comment_full_text_preserved':True,
        'stable_ids_preserved':True,'geometry_undo_redo_save_reopen':True,
        'native_uuid_and_code_tampering_rejected':True,'working_project':str(created['project'])}
    if with_network:
        network=build_network(capture(project))
        assert network['summary'] == source_network['summary']
        assert sum(issue['kind']=='MISSING_BUSINESS_CODE' for issue in network['issues'])==3
        result['network_summary']=network['summary']
        result['network_issues_by_kind']={kind:sum(i['kind']==kind for i in network['issues']) for kind in sorted({i['kind'] for i in network['issues']})}
        result['network_issue_details']='network-issues.json'
        result['connectivity_meaning']=evidence['connectivity_meaning']
    project.clear()
    after=file_hashes(root)
    assert before==after,'formal delivery changed'
    result['source_file_hashes_unchanged']=True
    result['source_file_count']=len(before)
    (output/'source-hashes.json').write_text(json.dumps(before,indent=2),encoding='utf-8')
    (output/'indonesia-native-report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return result


if __name__=='__main__':
    app=QgsApplication([],False)
    app.initQgis()
    print(json.dumps(run(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),'--network' in sys.argv[3:]),ensure_ascii=False,indent=2))

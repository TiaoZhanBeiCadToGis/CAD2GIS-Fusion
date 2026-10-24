"""Native evidence tools: verified drawings, proposal scenarios and rechecks."""
import json
import re
from pathlib import Path
from uuid import uuid4


class EvidenceTools:
    def _current_evidence(self):
        from .editing import read_working_delivery
        from .network import capture
        delivery = read_working_delivery(self.project)
        if not delivery:
            raise ValueError('请先在编辑页创建工程工作层。')
        return delivery, capture(self.project)

    def _bundle(self, delivery):
        from cad2gis.source_replay import load_bundle, file_hash, write_bundle
        from cad2gis.config import PROJECT_ROOT
        source_hash = delivery['manifest']['source']['sha256'].lower()
        root = Path(delivery['workspace'])
        candidates = [root/'source_evidence', Path(delivery['report_path']).parent/'audit/source_evidence']
        for directory in candidates:
            if (directory/'source_index.json').is_file():
                return directory, load_bundle(directory, source_hash)
        # Legacy deliveries can be upgraded only by the SAME original hash.
        name=delivery['manifest']['source']['name']
        source=Path(PROJECT_ROOT)/'data/cad_input'/Path(name).name
        if not source.is_file() or file_hash(source)!=source_hash:
            raise ValueError('原图证据包缺失。请重新转换同一原图，或在证据面板绑定 SHA256 相同的 DWG/DXF。')
        return self.bind_source(source, delivery=delivery)

    def bind_source(self, path, delivery=None):
        from cad2gis.source_replay import file_hash, write_bundle
        from cad2gis.intake import inspect_drawing
        from cad2gis.config import PROJECT_ROOT
        if delivery is None:
            delivery,_=self._current_evidence()
        source_hash=delivery['manifest']['source']['sha256'].lower()
        if file_hash(path)!=source_hash:
            raise ValueError('选定原图与当前工程来源 SHA256 不一致。')
        inspection=inspect_drawing(path)
        dxf=Path(path) if Path(path).suffix.lower()=='.dxf' else Path(PROJECT_ROOT)/'data/temp/intake'/source_hash/'drawing.dxf'
        directory=Path(delivery['workspace'])/'source_evidence'
        index=write_bundle(dxf,path,directory,source_crs=delivery['manifest']['crs'].get('source_epsg'))
        return directory,index

    def _selected_uuid(self, snapshot, object_id):
        if object_id:
            if object_id not in {r['id'] for r in snapshot['objects']}:
                raise ValueError('Object UUID is not in the current work snapshot')
            return object_id
        from .editing import working_layers
        selected=[str(f['fw_uuid']) for l in working_layers(self.project).values() for f in l.getSelectedFeatures()]
        if len(selected)!=1:
            raise ValueError('请选择一个工程对象，或提供当前对象 UUID。')
        return selected[0]

    def _source_evidence(self, object_id=None, layout_name='Model', render=True):
        from cad2gis.source_replay import source_handles,replay
        delivery,snapshot=self._current_evidence(); directory,index=self._bundle(delivery)
        object_id=self._selected_uuid(snapshot,object_id)
        row=next(r for r in snapshot['objects'] if r['id']==object_id)
        handles=source_handles(row['properties'])
        hits=[r for r in index['records'] if r['handle'] in handles and r['layout']==layout_name]
        result=dict(object_id=object_id,input_fingerprint=snapshot['fingerprint'],source_handles=handles,
            source_sha256=index['source_sha256'],dxf_sha256=index['dxf_sha256'],layout=layout_name,
            occurrence_count=len(hits),occurrences=hits,limitations=index['limitations'],source_modified=False)
        result['render_scope_note'] = '回放仅含occurrences中列出的原图实体；其他边界或背景没有被自动加入，不能声称它们出现在此图中。'
        if render:
            out=Path(delivery['workspace'])/'analysis'/('source-replay-'+uuid4().hex[:10])
            receipt=replay(directory,handles,expected_source_sha256=index['source_sha256'],output_dir=out,layout_name=layout_name)
            result.update(html_path=receipt['html_path'],svg_path=receipt['svg_path'])
            self._last_evidence_path=receipt['html_path']
            self._last_evidence_svg=receipt['svg_path']
        return result

    def _length_evidence(self, object_id=None):
        from types import SimpleNamespace
        from shapely.geometry import shape
        from cad2gis.length_evidence import feature_lengths
        delivery,snapshot=self._current_evidence();directory,index=self._bundle(delivery)
        object_id=self._selected_uuid(snapshot,object_id)
        row=next(r for r in snapshot['objects'] if r['id']==object_id)
        dimension_file=directory/'dimensions.json'
        if not dimension_file.is_file():
            raise ValueError('长度证据缺失，请重新生成原图证据包。')
        dimensions=json.loads(dimension_file.read_text(encoding='utf-8'))
        feature=SimpleNamespace(handle=row['properties'].get('HANDLE',object_id),
            fixed_props=row['properties'],geometry=shape(row['geometry']))
        result=feature_lengths([feature],dimensions,source_crs=index['source_crs'],target_crs=snapshot['crs'])
        for item in result.get('features', []):
            labels = []
            for dim in item.get('dimensions', []):
                label = dim.get('rendered_text', '')
                if isinstance(label, list):
                    label = label[0] if len(label)==1 else ''
                match = re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*m\s*', str(label), re.I)
                if not match:
                    labels = []
                    break
                labels.append(float(match[1]))
            item['rendered_label_sum_m'] = (sum(labels) if labels and
                item['annotation_status']=='UNIQUE_SPANS_FULL_COVERAGE' else None)
            if item['rendered_label_sum_m'] is not None and item.get('geodesic_m') is not None:
                item['paper_minus_geodesic_m'] = item['rendered_label_sum_m'] - item['geodesic_m']
            item['reading_note'] = ('rendered_label_sum_m仅是纸面显示数字的算术和；annotated_total是未取整的尺寸几何和，'
                '不是纸面标签合计。两者都不是实测工程量。没有项目容差，不能判断差异在允许误差内。')
        return dict(result,object_id=object_id,input_fingerprint=snapshot['fingerprint'],
            source_sha256=index['source_sha256'],dimension_inventory=dimensions['status_counts'],
            limitations=dimensions['limitations'])

    def _review_evidence_assurance(self, assurance, snapshot):
        from cad2gis.design.review_evidence import enrich_assurance
        delivery,_=self._current_evidence();directory,index=self._bundle(delivery)
        dimensions=json.loads((directory/'dimensions.json').read_text(encoding='utf-8'))
        return enrich_assurance(assurance,snapshot,index,dimensions)

    def _explain_review_issue(self, object_id=None, rule_id=None):
        from cad2gis.design.evidence_loop import explain_service_zone
        from cad2gis.design.review_evidence import explain_missing_code,evidence_dossiers,GAP_REQUIREMENTS
        from cad2gis.design.live_network import _unnamed_source_premise
        delivery,snapshot=self._current_evidence();directory,index=self._bundle(delivery)
        if rule_id in GAP_REQUIREMENTS:
            dimensions=json.loads((directory/'dimensions.json').read_text(encoding='utf-8'))
            return evidence_dossiers(snapshot,index,dimensions)[rule_id]
        if rule_id not in (None,'TOP-004','MISSING_BUSINESS_CODE'):
            raise ValueError('Unsupported review issue')
        object_id=self._selected_uuid(snapshot,object_id)
        row=next(r for r in snapshot['objects'] if r['id']==object_id)
        if rule_id=='MISSING_BUSINESS_CODE' or rule_id is None and _unnamed_source_premise(row):
            return explain_missing_code(snapshot,object_id,index)
        result = explain_service_zone(snapshot,object_id,directory,index['source_sha256'])
        # Distinguish the FAT sub-area from the larger ZPM/ZNRO boundary in prose
        # as well as booleans; otherwise a model can attach one distance to both.
        facts = []
        if 'source_area_covers_point' in result:
            facts.append('用户点%s原图 FAT 小区 %s 内。' %
                         ('位于' if result['source_area_covers_point'] else '不在', result.get('service_area_handle','')))
        if 'source_boundary_covers_point' in result:
            facts.append('用户点%s原图大边界 %s 内。' %
                         ('位于' if result['source_boundary_covers_point'] else '不在', result.get('source_boundary_handle','')))
        if result.get('outside_current_zone_m') is not None:
            facts.append('距当前关联 ZPM 区域的外部距离为 %.3f 米；此数值不代表距 FAT 小区的距离。' % result['outside_current_zone_m'])
        result['geometry_verdict'] = facts
        return result

    def _prepare_boundary_revision(self, object_id, input_fingerprint):
        from cad2gis.design.evidence_loop import boundary_proposal
        delivery,snapshot=self._current_evidence();directory,index=self._bundle(delivery)
        if snapshot['fingerprint']!=input_fingerprint:
            raise ValueError('STALE_REVIEW · 请重新解释当前问题。')
        plan=boundary_proposal(snapshot,object_id,directory,index['source_sha256'])
        plan['source_index_sha256']=index['index_sha256']
        return self._scenario_proposal(snapshot,plan)

    def _scenario_proposal(self,snapshot,plan):
        from cad2gis.design.live_network import apply_plan
        from cad2gis.design.evidence_loop import review_service_zones
        if snapshot.get('unsaved'):
            raise ValueError('工作层有未保存编辑；请先保存，再预览独立场景。')
        ids=[c['id'] for c in plan['candidates']]
        proposed=apply_plan(snapshot,plan,ids)
        before=review_service_zones(snapshot);after=review_service_zones(proposed)
        proposal_id=uuid4().hex
        self.proposals[proposal_id]=dict(kind='evidence_scenario',token=self._token(),snapshot=snapshot,
            plan=plan,ids=ids,before=before)
        return dict(requires_approval=True,proposal_id=proposal_id,engineering_approval=False,
            preview=dict(kind=plan['kind'],input_fingerprint=snapshot['fingerprint'],
                changed_objects=[i for c in plan['candidates'] for i in c.get('geometry_updates',{})],
                diff=[c.get('diff',{}) for c in plan['candidates']],
                evidence=[c.get('evidence',{}) for c in plan['candidates']],
                top004_before=before['status'],top004_predicted=after['status'],
                output='独立、可重开的设计场景；原图和父版本保留；需工程复核'))

    def _approve_evidence_scenario(self,proposal):
        from .network import fork_scenario,capture
        from cad2gis.design.live_assurance import assess_design
        delivery,_=self._current_evidence()
        plan=proposal['plan']
        if plan['kind']=='EVIDENCE_BOUNDARY_SCENARIO':
            _,index=self._bundle(delivery)
            if index['index_sha256']!=plan['source_index_sha256']:
                raise ValueError('STALE_SOURCE_EVIDENCE · 原图证据已改变，请重新生成提案。')
        elif plan['kind']=='CONTROL_POINT_CALIBRATION':
            from cad2gis.control_points import verify_report
            ident=plan['candidates'][0]['evidence']['calibration_id']
            report=json.loads((Path(delivery['workspace'])/'calibration'/(ident+'.json')).read_text(encoding='utf-8'))
            verify_report(report)
            if report['report_sha256']!=ident or report['source_sha256']!=delivery['manifest']['source']['sha256'].lower():
                raise ValueError('STALE_CALIBRATION_REPORT · 校准依据已改变，请重新生成提案。')
        parent=self.project.fileName()
        path=fork_scenario(self.project,proposal['snapshot'],proposal['plan'],proposal['ids'])
        # Apply completed. If reassessment fails, report that state explicitly.
        receipt=dict(ok=True,applied=True,scenario_project=str(path),parent_project=parent,
            original_drawing_modified=False,engineering_approval=False,
            before_top004=proposal['before']['status'],status='APPLIED_RECHECK_REQUIRED')
        self._review_state=None
        try:
            snapshot=capture(self.project);assurance=assess_design(snapshot)
            receipt.update(status='APPLIED_AND_RECHECKED',after_top004=assurance['service_zone_review']['status'],
                input_fingerprint=snapshot['fingerprint'],summary=assurance['summary'],
                design_status=assurance['status'])
            undo_id=uuid4().hex
            self.undos[undo_id]=dict(kind='evidence_scenario',parent_project=parent,
                scenario_project=str(path),fingerprint=snapshot['fingerprint'])
            receipt['undo_id']=undo_id
        except Exception as exc:
            receipt['recheck_error']=str(exc)
        (Path(path).parent/'agent_receipt.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf-8')
        return receipt

    def _undo_evidence_scenario(self,undo_id,undo):
        from .network import capture
        current=capture(self.project)
        if (current.get('unsaved') or Path(self.project.fileName()).resolve()!=Path(undo['scenario_project']).resolve()
                or current['fingerprint']!=undo['fingerprint']):
            raise ValueError('设计场景已有后续编辑，拒绝自动切回；请保存并手动打开父版本。')
        if not self.project.read(undo['parent_project']):
            raise ValueError('父版本工程无法重开；场景文件仍保留。')
        del self.undos[undo_id]
        return dict(restored_parent=undo['parent_project'],retained_scenario=undo['scenario_project'],source_modified=False)

    def register_control_points(self,points,*,source_crs,target_crs,tolerance_m,method):
        from cad2gis.control_points import fit_control_points
        delivery,snapshot=self._current_evidence()
        report=fit_control_points(points,source_crs=source_crs,target_crs=target_crs,tolerance_m=tolerance_m,
            method=method,source_sha256=delivery['manifest']['source']['sha256'].lower())
        directory=Path(delivery['workspace'])/'calibration';directory.mkdir(exist_ok=True)
        path=directory/(report['report_sha256']+'.json')
        path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        return dict(report,calibration_id=report['report_sha256'],report_path=str(path))

    def _calibration_status(self):
        from cad2gis.control_points import verify_report
        delivery,snapshot=self._current_evidence();directory=Path(delivery['workspace'])/'calibration'
        reports=[]
        for path in sorted(directory.glob('*.json')):
            report=json.loads(path.read_text(encoding='utf-8'));verify_report(report)
            if report.get('source_sha256')!=delivery['manifest']['source']['sha256'].lower():
                raise ValueError('Calibration report belongs to a different source drawing')
            reports.append({k:report.get(k) for k in ('status','source_crs','target_crs','control_count','check_count','control_statistics','check_statistics','report_sha256','warnings')})
        applied=set()
        for row in snapshot['objects']:
            raw=row['properties'].get('fw_revision_evidence')
            if raw:
                evidence=json.loads(raw)
                if evidence.get('calibration_id'):applied.add(evidence['calibration_id'])
        return dict(status='APPLIED_DESIGN_REQUIRES_REVIEW' if applied else 'PENDING_CONTROL_POINTS' if not reports else 'REPORTS_AVAILABLE',reports=reports,applied_report_ids=sorted(applied),
            engineering_approval=False,note='在“原图证据与校准”面板导入有来源的控制点及独立检查点；Agent 不猜测控制点。')

    def _prepare_calibration(self,calibration_id):
        import re
        from pyproj import Transformer
        from shapely.geometry import shape,mapping
        from shapely.ops import transform
        from cad2gis.control_points import calibrate_geometries,verify_report
        from .editing import working_layers
        from qgis.core import QgsWkbTypes
        delivery,snapshot=self._current_evidence()
        if any('calibration_id' in str(r['properties'].get('fw_revision_evidence','')) for r in snapshot['objects']):
            raise ValueError('This scenario already contains calibrated geometry; reopen the uncalibrated parent before fitting or applying another calibration.')
        if not re.fullmatch('[0-9a-f]{64}',calibration_id):
            raise ValueError('Unknown calibration report ID')
        report=json.loads((Path(delivery['workspace'])/'calibration'/(calibration_id+'.json')).read_text(encoding='utf-8'))
        verify_report(report)
        if report['report_sha256']!=calibration_id:
            raise ValueError('Calibration report ID differs from its contents')
        if report['source_sha256']!=delivery['manifest']['source']['sha256'].lower():
            raise ValueError('Calibration belongs to a different source drawing')
        if report['source_crs']=='LOCAL':
            raise ValueError('LOCAL CAD calibration must be applied before assigning a GIS CRS; use the calibration CLI.')
        if any(QgsWkbTypes.hasM(l.wkbType()) for l in working_layers(self.project).values()):
            raise ValueError('M coordinates require a dimension-preserving calibration adapter')
        to_source=Transformer.from_crs(snapshot['crs'],report['source_crs'],always_xy=True)
        to_work=Transformer.from_crs(report['target_crs'],snapshot['crs'],always_xy=True)
        inputs=[transform(to_source.transform,shape(r['geometry'])) for r in snapshot['objects']]
        revised=calibrate_geometries(inputs,report)
        evidence=dict(status='CALIBRATED_DESIGN_REQUIRES_REVIEW',calibration_id=calibration_id,
            source_sha256=report['source_sha256'],check_statistics=report['check_statistics'])
        changes={r['id']:mapping(transform(to_work.transform,g)) for r,g in zip(snapshot['objects'],revised)}
        candidate=dict(id='CALIBRATE-'+calibration_id[:20],geometry_updates=changes,additions=[],evidence=evidence,
            updates={i:{'fw_status':'DRAFT','fw_revision_evidence':json.dumps(evidence)} for i in changes},
            diff=dict(changed_count=len(changes),method=report['method'],target_crs=report['target_crs']))
        return self._scenario_proposal(snapshot,dict(kind='CONTROL_POINT_CALIBRATION',rule_version='FW-CALIBRATION-1',
            fingerprint=snapshot['fingerprint'],candidates=[candidate]))

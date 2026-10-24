"""Explain verified source facts and missing engineering evidence without inventing it.

The native boundary verifies the bundle before calling this detached-data module.
Text/layout hits are search leads, never asset assignments or proof of compliance.
"""
from collections import Counter
from copy import deepcopy
import math
import re

from pyproj import Transformer
from shapely.geometry import shape

from .live_network import fingerprint, _unnamed_source_premise
from ..source_replay import source_handles


GAP_REQUIREMENTS = {
    'FW-A-CAD_FIDELITY': [
        '原始 DWG 在原制图软件中的对象/属性清单或可信对照导出，核对 DXF 转换损失',
        '外参、字体、代理对象、OLE/图片依赖的可用性与人工回放检查记录',
        '按原图抽样的独立标注，覆盖图形、属性、拓扑及漏转对象，并记录源文件摘要与审阅人',
        '实测控制点和独立检查点、目标坐标系、允许误差；实际报告状态另由calibration_status核验',
    ],
    'FW-A-OPTICAL_BUDGET': [
        '逐条 OLT 至终端路径及对应设备/端口/纤芯接续表，绑定当前对象编码',
        '设备型号、波长、发射/接收门限或允许光功率预算',
        '各段光纤衰减、连接器/熔接损耗、各级分光比及插入损耗、设计余量与依据',
    ],
    'FW-A-COMMON_RISK': [
        '主备路径与物理管道/杆路/桥梁/交越点的对应表及共同风险组 SRLG',
        '逐纤、逐端口占用/预留/可用清单及核查时间，不能用总容量替代可用容量',
        '项目要求的物理独立性范围、故障场景与可用容量验收依据',
    ],
    'FW-A-POWER_CLEARANCE': [
        '与通信路由对应的电力线路位置、电压等级及交越/平行区段',
        '交越点高程、弧垂或地下埋深及净距实测数据、测量条件和精度',
        '适用于本工程的规范版本/具体条款、对应电压与场景的净距限值',
    ],
}


def _text(value):
    return '' if value is None else str(value).strip()


def _leads(records, pattern):
    matches = [r for r in records if re.search(pattern, _text(r.get('text')), re.I)]
    # Repeated title blocks are occurrences, not independent evidence sources.
    unique = {}
    for r in sorted(matches, key=lambda v: v['occurrence_id']):
        key = (r['handle'], r.get('text'))
        unique.setdefault(key, dict(handle=r['handle'], text=r.get('text'),
            layer=r.get('layer'), layouts=set(), occurrences=0))
        unique[key]['layouts'].add(r['layout'])
        unique[key]['occurrences'] += 1
    rows = [dict(r, layouts=sorted(r['layouts'])) for r in unique.values()]
    return dict(unique_source_texts=len(rows), occurrence_count=len(matches),
                examples=rows[:8], examples_truncated=len(rows) > 8,
                authority='SOURCE_TEXT_LEAD_ONLY_NOT_ASSET_ASSIGNMENT')


def explain_missing_code(snapshot, object_id, index):
    row = next((r for r in snapshot['objects'] if r['id'] == object_id), None)
    if row is None or not _unnamed_source_premise(row) or _text(row['properties'].get('CODE')):
        raise ValueError('Object is not an unnumbered source premise')
    p = row['properties']; handle = _text(p.get('SOURCE_HANDLE')).upper()
    hits = [r for r in index['records'] if r['handle'] == handle and r['layout'] == 'Model'
            and not r.get('insert_chain') and r['type'] in ('TEXT', 'MTEXT')]
    anchor = hits[0] if len(hits) == 1 else None
    declared_label = _text(p.get('SOURCE_PREMISE_LABEL') or p.get('ORIGINAL_ID') or p.get('NOM_BATIMENT'))
    label_agrees = bool(anchor and declared_label and _text(anchor.get('text')) == declared_label)
    distance = None
    if anchor and anchor.get('geometry') and index.get('source_crs') and snapshot.get('crs'):
        try:
            crs = index['source_crs']
            crs = 'EPSG:' + str(crs) if isinstance(crs, int) else crs
            trans = Transformer.from_crs(crs, snapshot['crs'], always_xy=True)
            x, y = trans.transform(*anchor['geometry']['coordinates'][:2], errcheck=True)
            candidate = shape(row['geometry'])
            if candidate.geom_type == 'Point' and all(math.isfinite(v) for v in (x, y)):
                distance = math.hypot(candidate.x-x, candidate.y-y)
        except (TypeError, ValueError, RuntimeError):
            pass
    numeric = re.fullmatch(r'\d+', _text(anchor.get('text'))) if anchor else None
    diagnosis = ('SOURCE_IDENTITY_CONFLICT' if not label_agrees else
                 'WORKING_PREMISE_MOVED' if distance is not None and distance > .01 else
                 'NUMERIC_SOURCE_CODE_UNRESOLVED' if numeric else 'NAMED_PREMISE_WITHOUT_BUSINESS_CODE')
    numbers = re.findall(r'\d+', _text(anchor.get('text'))) if anchor else []
    collisions = [dict(handle=r['handle'], text=r.get('text'), layer=r.get('layer'))
        for r in index['records'] if r['layout'] == 'Model' and not r.get('insert_chain')
        and r.get('text') in numbers and r['handle'] != handle][:10]
    boxes = [r for r in snapshot['objects'] if r['role'] == 'BOITE'
             and _text(r['code']) and r['code'] == p.get('BPE_CODE')]
    return dict(rule_id='FW-A-TOPOLOGY', issue_code='MISSING_BUSINESS_CODE',
        object_id=object_id, input_fingerprint=fingerprint(snapshot), diagnosis=diagnosis,
        status='BLOCKED_PENDING_EVIDENCE', source_handle=handle, source_sha256=index['source_sha256'],
        source_index_sha256=index['index_sha256'], source_occurrences=hits,
        source_label_matches=label_agrees, source_anchor_delta_m=distance,
        source_anchor_basis='Declared source CRS to current metric CRS; this is not surveyed accuracy',
        name=declared_label, current_code=row['code'], candidate_code=p.get('CODE_CANDIDATE'),
        candidate_authority='TECHNICAL_CANDIDATE_NOT_OFFICIAL_ASSET_CODE',
        service_box=dict(code=p.get('BPE_CODE'), matching_objects=len(boxes),
                         source_handle=p.get('SERVICE_BOITE_SOURCE_HANDLE')),
        numeric_name_tokens=numbers, existing_numeric_homepass_examples=collisions,
        explanation='原图名称可证明对象存在，名称内数字不自动构成地址业务编码。UUID/HANDLE可定位但不能代替必填CODE；不得提升技术候选编码或借用邻近编号。',
        missing_evidence=[
            '业主确认的地址/资产编码表：原图SHA256、SOURCE_HANDLE、建筑名称、正式CODE与审核人/日期',
            '若业主允许新编：适用的命名规则、号段及该对象的唯一分配记录',
        ],
        next_steps=['保留原名称、位置、来源HANDLE和已有关联，CODE留空且保持阻断',
                    '取得明确对象对应表后，核对同角色唯一性及所有引用，再通过受控编辑写入并重跑审查'],
        automatic_apply=False, engineering_approval=False)


def evidence_dossiers(snapshot, index, dimensions=None):
    records = index['records']; handles = {r['handle'] for r in records}
    binding = dict(source_sha256=index['source_sha256'], source_index_sha256=index['index_sha256'],
                   dxf_sha256=index['dxf_sha256'], input_fingerprint=fingerprint(snapshot))
    rows = [r for r in snapshot['objects'] if r.get('role') != 'ROAD']
    missing_handles = [dict(object_id=r['id'], role=r['role'],
        declared_handles=source_handles(r['properties']),
        unresolved_handles=sorted(set(source_handles(r['properties'])) - handles),
        reason='UNRESOLVED_DECLARED_HANDLE' if source_handles(r['properties']) else 'NO_EXPLICIT_SOURCE_HANDLE')
        for r in rows if not source_handles(r['properties']) or
        not all(h in handles for h in source_handles(r['properties']))]
    resolved = len(rows) - len(missing_handles)
    base = {rule: dict(rule_id=rule, status='UNASSESSED', binding=binding,
        missing_evidence=list(required), required_evidence=list(required), automatic_apply=False,
        engineering_approval=False) for rule, required in GAP_REQUIREMENTS.items()}
    base['FW-A-CAD_FIDELITY'].update(
        available_evidence=dict(bundle_integrity='VERIFIED_BY_NATIVE_BOUNDARY',
            indexed_occurrences=len(records), layout_counts=index['layout_counts'],
            objects_with_all_declared_handles_resolved=resolved, business_objects=len(rows),
            source_reference_gaps=missing_handles[:20], source_reference_gaps_truncated=len(missing_handles)>20,
            denominator='Current delivered objects only; not source object recall',
            unresolved_block_references=index.get('unresolved', []),
            dimension_status_counts=(dimensions or {}).get('status_counts', {})),
        reason='已验证证据包摘要、来源可定位性和标注清单；尚未验证原生DWG到DXF的完整性、所有语义/拓扑正确性及绝对坐标精度。',
        verified_scope='HASH_BINDING_AND_DECLARED_HANDLE_RESOLUTION_ONLY')
    base['FW-A-OPTICAL_BUDGET'].update(
        available_evidence=dict(text_leads=_leads(records, r'\b(splitter|splicing|attenuation|dBm?|OLT|1\s*:\s*\d+)\b'),
            splicing_layouts=sorted(n for n in index['layout_counts'] if 'SPLIC' in n.upper()),
            cable_count=sum(r['role'] == 'CABLE' for r in rows)),
        reason='原图分光/接续文字和布局是可复核线索；图例中的1:8不能分配给每个设备，OLT占位名称和图可达性不能证明完整光预算。')
    base['FW-A-POWER_CLEARANCE'].update(
        available_evidence=dict(text_leads=_leads(records, r'\b(PLN|VOLTAGE|GARDU|ELECTRIC|POWER\s+(?:LINE|POLE|CABLE|TRANSMISSION))\b')),
        reason='电力图例或杆标识不等于完整电力线路、电压和高程/弧垂实测；二维交叉不能判定垂直净距。')
    base['FW-A-COMMON_RISK'].update(
        available_evidence=dict(role_counts=dict(Counter(r['role'] for r in rows)),
            cables_with_carrier_reference=sum(r['role']=='CABLE' and bool(r['properties'].get('CODE_INFRA')) for r in rows)),
        reason='载体引用和图连通可用于风险排查，但不同图边不证明物理独立，容量声明不证明逐纤和端口可用。')
    return base


def enrich_assurance(assurance, snapshot, index, dimensions=None):
    """Add explanations, preserving every blocking decision and unassessed scope."""
    result = deepcopy(assurance)
    dossiers = evidence_dossiers(snapshot, index, dimensions)
    result['evidence_binding'] = next(iter(dossiers.values()))['binding']
    result['evidence_dossiers'] = dossiers
    diagnoses = {}
    for finding in result['findings']:
        if finding['issue_code'] == 'MISSING_BUSINESS_CODE':
            diagnosis = explain_missing_code(snapshot, finding['object_id'], index)
            diagnoses[finding['object_id']] = diagnosis
            finding.update(evidence_summary=diagnosis, missing_evidence=diagnosis['missing_evidence'],
                           recommendation='；'.join(diagnosis['next_steps']))
    for collection in ('checks', 'unassessed'):
        for check in result[collection]:
            if check['id'] in dossiers:
                check.update(dossiers[check['id']])
                check['recommendation'] = '；'.join(check['missing_evidence'])
            if check['id'] == 'FW-A-TOPOLOGY' and diagnoses:
                check['evidence_summary'] = list(diagnoses.values())
                check['missing_evidence'] = next(iter(diagnoses.values()))['missing_evidence']
    return result

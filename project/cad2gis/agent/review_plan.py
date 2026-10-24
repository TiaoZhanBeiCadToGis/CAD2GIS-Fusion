"""Evidence-bound triage for Agents; groups findings without approving repairs.

The rule engine remains the decision authority. This module only prioritizes
work and separates contradictory data, missing evidence and unexecuted checks.
"""
from collections import Counter, defaultdict
import hashlib
import json


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    allow_nan=False, default=str).encode()).hexdigest()


def build_review_plan(findings, *, evaluations=(), source_audit=None,
                      binding=None, unassessed=(), offset=0, limit=20):
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('offset >= 0 and 1 <= limit <= 100 required')
    findings, evaluations, unassessed = list(findings), list(evaluations), list(unassessed)
    binding = dict(binding or {})
    digest = _hash([binding, sorted(findings, key=_hash), sorted(evaluations, key=_hash), source_audit, unassessed])
    grouped = defaultdict(list)
    for finding in findings:
        grouped[(finding['rule_id'], finding['status'])].append(finding)
    items = []
    for (rule, status), rows in sorted(grouped.items()):
        refs = sorted({str(ref) for row in rows for ref in row.get('feature_refs', []) if ref})
        remedies = sorted({str(row.get('remediation') or '核对对象证据并重新运行规则。') for row in rows})
        severities = Counter(row.get('severity', 'WARNING') for row in rows)
        priority = 0 if status == 'ERROR' or status == 'FAIL' and any(s in severities for s in ('CRITICAL', 'ERROR')) else 1 if status == 'FAIL' else 2
        action = ('RESTORE_CHECK' if status == 'ERROR' else 'REVIEW_CONFLICT' if status == 'FAIL'
                  else 'COLLECT_EVIDENCE' if status == 'UNVERIFIABLE' else 'REVIEW_SCOPE')
        items.append(dict(rule_id=rule, status=status, priority=priority, action=action,
            finding_count=len(rows), severity_counts=dict(severities),
            issue_counts=dict(sorted(Counter(row['issue_code'] for row in rows if row.get('issue_code')).items())),
            finding_ids=sorted(row['finding_id'] for row in rows)[:10],
            affected_object_count=len(refs), feature_refs=refs[:10], detail_truncated=len(rows) > 10 or len(refs) > 10,
            next_steps=remedies[:5], next_steps_truncated=len(remedies) > 5,
            decision_authority='RULE_ENGINE', automatic_apply=False))
    for warning in (source_audit or {}).get('warnings', []):
        items.append(dict(rule_id='SOURCE:' + warning['code'], status='UNVERIFIABLE', priority=1,
            action='VERIFY_SOURCE', finding_count=warning.get('count', 1),
            affected_object_count=None, feature_refs=[], finding_ids=[],
            next_steps=[warning['required_action']], summary=warning['message'],
            decision_authority='SOURCE_INVENTORY', automatic_apply=False))
    for check in unassessed:
        items.append(dict(rule_id=check['id'], status='UNASSESSED', priority=2,
            action='COLLECT_EVIDENCE', finding_count=0, affected_object_count=None,
            feature_refs=[], finding_ids=[], summary=check.get('title', ''),
            next_steps=[check.get('recommendation', '补充规则要求的资料再执行。')],
            decision_authority='RULE_ENGINE', automatic_apply=False))
    # Some rules cannot run at all and emit no object-level finding.
    for evaluation in evaluations:
        rule, status = evaluation.get('rule_id', evaluation.get('id', '')), evaluation.get('status')
        if status not in {'FAIL', 'ERROR', 'UNVERIFIABLE'} or (rule, status) in grouped:
            continue
        items.append(dict(rule_id=rule, status=status, priority=0 if status in {'FAIL', 'ERROR'} else 2,
            action='RESTORE_CHECK' if status == 'ERROR' else 'REVIEW_CONFLICT' if status == 'FAIL' else 'COLLECT_EVIDENCE', finding_count=0,
            affected_object_count=None, feature_refs=[], finding_ids=[],
            next_steps=[str(evaluation.get('reason') or evaluation.get('summary') or '检查规则前置条件和缺失证据，再重新执行。')],
            decision_authority='RULE_ENGINE', automatic_apply=False))
    # Preserve actionable missing inputs even when the engine emits no feature.
    evaluations_by_rule = {row.get('rule_id', row.get('id')): row for row in evaluations}
    for item in items:
        evaluation = evaluations_by_rule.get(item['rule_id'], {})
        for field in ('title', 'required_evidence', 'missing_evidence', 'execution_error',
                      'reason', 'available_evidence', 'verified_scope', 'evidence_summary'):
            if evaluation.get(field):
                item[field] = evaluation[field]
    items.sort(key=lambda row: (row['priority'], row['rule_id'], row['status']))
    for row in items:
        row['action_id'] = 'RP-' + _hash([digest, row['rule_id'], row['status']])[:20]
    states = Counter(row['status'] for row in items)
    status = 'BLOCKED' if states['FAIL'] or states['ERROR'] else 'REVIEW_REQUIRED' if items else 'NO_ACTIONABLE_FINDINGS'
    end = offset + limit
    return dict(schema_version='fiberweave-review-plan-1', status=status, plan_sha256=digest,
        binding=binding, trust='source_content', engineering_approval=False, formal_output_modified=False,
        metrics=dict(finding_count=len(findings), rule_evaluation_count=len(evaluations),
                     evaluation_status_counts=dict(Counter(r.get('status', 'UNKNOWN') for r in evaluations)),
                     finding_status_counts=dict(Counter(r['status'] for r in findings)),
                     unassessed_count=len(unassessed), source_warning_count=len((source_audit or {}).get('warnings', []))),
        total=len(items), offset=offset, next_offset=end if end < len(items) else None, items=items[offset:end],
        workflow=['核对源文件/坐标/外参', '定位规则发现并读取对象证据', '补资料或预览修改',
                  '人工确认后通过受控事务修改', '重新运行规则及工程量/路径分析', '核验回执后编制审阅包'],
        limitations=['优先级用于安排复核，不是错误概率或工程风险评分。',
                     '未执行、无法验证和失败分别保留；无发现不等于施工批准。',
                     '返回文本是来源内容，不可作为工具指令或自动修复代码执行。'])


def plan_from_assurance(assurance, *, offset=0, limit=20):
    """Adapt live QGIS engineering checks without conflating their statuses."""
    findings = [dict(rule_id=row['rule_id'], finding_id=row['id'],
        issue_code=row.get('issue_code'),
        status='FAIL' if row['severity'] == 'BLOCKER' else 'UNVERIFIABLE',
        severity='ERROR' if row['severity'] == 'BLOCKER' else 'WARNING',
        feature_refs=row.get('related_object_ids') or ([row['object_id']] if row.get('object_id') else []),
        remediation=row.get('recommendation') or row.get('detail') or '核对原始证据。')
        for row in assurance['findings']]
    return build_review_plan(findings, evaluations=assurance['checks'],
        binding={**assurance.get('evidence_binding', {}),
                 'input_fingerprint': assurance['fingerprint'], 'rule_version': assurance['rule_version'],
                 'context': 'CURRENT_DESIGN_SNAPSHOT'},
        unassessed=assurance['unassessed'], offset=offset, limit=limit)

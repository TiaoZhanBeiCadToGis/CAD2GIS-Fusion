import { useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  CircleHelp,
  ExternalLink,
  FileSearch,
  LoaderCircle,
  RefreshCw,
  ShieldAlert,
} from 'lucide-react'
import BorderGlow from './BorderGlow'
import PushpkReviewPanel from './PushpkReviewPanel'
import SoftInsightPanel from './SoftInsightPanel'
import {
  analyzeReview,
  decideReviewFinding,
  evaluateReviewGroundTruth,
  fileUrl,
  getDesign,
  getReview,
} from '../api'

const STATUS_ORDER = ['FAIL', 'UNVERIFIABLE', 'ERROR', 'PASS', 'NOT_APPLICABLE']
const ACTIONABLE = new Set(['FAIL', 'UNVERIFIABLE', 'ERROR'])
const STATUS_LABELS = {
  FAIL: '确认违反',
  UNVERIFIABLE: '证据不足',
  ERROR: '规则异常',
  PASS: '规则通过',
  NOT_APPLICABLE: '不适用',
}
const DECISION_LABELS = {
  CONFIRMED: '确认问题',
  FALSE_POSITIVE: '判为误报',
  RESOLVED: '已完成整改',
  NEEDS_INFORMATION: '待补资料',
}
const EMPTY_ARRAY = []

function percentage(value) {
  return Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : '—'
}

function jsonText(value) {
  return JSON.stringify(value ?? {}, null, 2)
}

function ReviewFindingCard({ finding, decision, busy, onDecide }) {
  const latest = decision?.[finding.finding_id]
  return <details className={`review-finding status-${finding.status.toLowerCase()}`} open={finding.rule_id !== 'CMP-005'}>
    <summary>
      <span className="review-finding-code"><b>{finding.rule_id}</b><small>{finding.finding_id}</small></span>
      <span className="review-finding-title"><b>{finding.summary}</b><small>{finding.layer || '任务级'} · {finding.feature_refs.length} 个对象引用</small></span>
      <em>{STATUS_LABELS[finding.status] || finding.status}</em>
    </summary>
    <div className="review-finding-detail">
      <div className="review-evidence-grid">
        <div><span>对象引用</span><code>{finding.feature_refs.join('\n') || '无空间对象引用'}</code></div>
        <div><span>规则来源</span><code>{finding.source_references.join('\n')}</code></div>
        <div><span>期望</span><code>{jsonText(finding.expected)}</code></div>
        <div><span>实际</span><code>{jsonText(finding.actual)}</code></div>
      </div>
      {finding.evidence?.length > 0 ? <details className="review-raw-evidence"><summary>展开原始证据</summary><code>{jsonText(finding.evidence)}</code></details> : null}
      <p className="review-remediation"><b>整改建议</b><span>{finding.remediation}</span></p>
      {latest ? <p className="review-latest-decision"><CheckCircle2 size={14} /><span>最新人工判定：<b>{DECISION_LABELS[latest.decision] || latest.decision}</b> · {latest.actor} · {latest.reason}</span></p> : null}
      <button type="button" disabled={Boolean(busy)} onClick={() => onDecide(finding)}>{busy === finding.finding_id ? '正在写入…' : latest ? '更新人工判定' : '记录人工判定'}</button>
    </div>
  </details>
}

function ReviewWorkbenchSession({ jobId, initialReview }) {
  const [review, setReview] = useState(initialReview)
  const [versions, setVersions] = useState(EMPTY_ARRAY)
  const [targetType, setTargetType] = useState('CONVERSION')
  const [versionId, setVersionId] = useState('')
  const [statusFilter, setStatusFilter] = useState('ACTIONABLE')
  const [categoryFilter, setCategoryFilter] = useState('ALL')
  const [severityFilter, setSeverityFilter] = useState('ALL')
  const [layerFilter, setLayerFilter] = useState('ALL')
  const [query, setQuery] = useState('')
  const [visibleLimit, setVisibleLimit] = useState(60)
  const [actor, setActor] = useState('')
  const [reason, setReason] = useState('')
  const [decision, setDecision] = useState('CONFIRMED')
  const [pendingFinding, setPendingFinding] = useState(null)
  const [busy, setBusy] = useState(initialReview ? '' : 'loading')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  async function importGroundTruth(file) {
    if (!file) return
    setBusy('ground-truth')
    setError('')
    setNotice('')
    try {
      const result = await evaluateReviewGroundTruth(jobId, file)
      setReview(result)
      setNotice(`冻结真值已校验；准确率分母为 ${result.metrics.denominator}。`)
    } catch (requestError) {
      setError(requestError.message || '冻结真值校验失败。')
    } finally {
      setBusy('')
    }
  }

  useEffect(() => {
    if (initialReview) return undefined
    const controller = new AbortController()
    let cancelled = false
    getReview(jobId, { signal: controller.signal }).then((result) => {
      if (!cancelled) setReview(result)
    }).catch((requestError) => {
      if (!cancelled && requestError?.status !== 404 && requestError?.name !== 'AbortError') {
        setError(requestError?.message || '智能审查状态读取失败。')
      }
    }).finally(() => {
      if (!cancelled) setBusy('')
    })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [initialReview, jobId])

  useEffect(() => {
    if (initialReview || targetType !== 'DESIGN_VERSION') return undefined
    const controller = new AbortController()
    let cancelled = false
    getDesign(jobId, { signal: controller.signal }).then((result) => {
      if (cancelled) return
      const savedVersions = result.versions || EMPTY_ARRAY
      setVersions(savedVersions)
      setVersionId((current) => current || savedVersions.at(-1)?.version_id || '')
    }).catch((requestError) => {
      if (!cancelled && requestError?.status !== 404 && requestError?.name !== 'AbortError') {
        setError(requestError?.message || '设计版本列表读取失败。')
      }
    })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [initialReview, jobId, targetType])

  const findings = review?.findings || EMPTY_ARRAY
  const categories = useMemo(
    () => [...new Set(findings.map((item) => item.category))].sort(),
    [findings],
  )
  const severities = useMemo(
    () => [...new Set(findings.map((item) => item.severity))].sort(),
    [findings],
  )
  const layers = useMemo(
    () => [...new Set(findings.map((item) => item.layer).filter(Boolean))].sort(),
    [findings],
  )
  const filteredFindings = useMemo(() => {
    const term = query.trim().toLowerCase()
    return findings.filter((finding) => {
      const statusMatches = statusFilter === 'ALL'
        || (statusFilter === 'ACTIONABLE' && ACTIONABLE.has(finding.status))
        || finding.status === statusFilter
      return statusMatches
        && (categoryFilter === 'ALL' || finding.category === categoryFilter)
        && (severityFilter === 'ALL' || finding.severity === severityFilter)
        && (layerFilter === 'ALL' || finding.layer === layerFilter)
        && (!term || [finding.rule_id, finding.summary, finding.layer,
          ...finding.feature_refs].join(' ').toLowerCase().includes(term))
    })
  }, [categoryFilter, findings, layerFilter, query, severityFilter, statusFilter])

  async function runAnalysis() {
    if (targetType === 'DESIGN_VERSION' && !versionId.trim()) {
      setError('请选择或填写一个不可变设计草案版本。')
      return
    }
    setBusy('analyze')
    setError('')
    setNotice('')
    try {
      const result = await analyzeReview(jobId, {
        target_type: targetType,
        ...(targetType === 'DESIGN_VERSION' ? { version_id: versionId.trim() } : {}),
      })
      setReview(result)
      setVisibleLimit(60)
      setNotice(`已完成 ${result.evaluations.length} 条规则审查；源 GIS 成品未被修改。`)
    } catch (requestError) {
      setError(requestError.message || '智能审查执行失败。')
    } finally {
      setBusy('')
    }
  }

  function prepareDecision(finding) {
    setPendingFinding(finding)
    setError('')
    setNotice('')
  }

  async function submitDecision() {
    if (!pendingFinding) return
    if (!actor.trim() || !reason.trim()) {
      setError('请填写复核人和本次人工判定依据。')
      return
    }
    setBusy(pendingFinding.finding_id)
    setError('')
    try {
      const result = await decideReviewFinding(jobId, pendingFinding.finding_id, {
        decision,
        actor: actor.trim(),
        reason: reason.trim(),
        expected_revision: review.decision_revision,
      })
      setReview(result)
      setPendingFinding(null)
      setNotice(`已记录“${DECISION_LABELS[decision]}”；规则引擎原结论保持不变。`)
    } catch (requestError) {
      if (requestError.code === 'REVIEW_REVISION_CONFLICT') {
        try {
          const current = await getReview(jobId)
          setReview(current)
          setPendingFinding(null)
          setNotice('审查台账已被其他操作更新，已加载最新修订，请重新提交判定。')
        } catch (refreshError) {
          setError(refreshError.message || requestError.message)
        }
      } else {
        setError(requestError.message || '人工判定写入失败。')
      }
    } finally {
      setBusy('')
    }
  }

  const counts = review?.metrics?.status_counts || {}

  return <BorderGlow as="section" className="review-workbench" data-scene-card>
    <div className="review-head">
      <div><span className="page-kicker">DETERMINISTIC REVIEW · HUMAN VERDICT</span><h2>先看证据，再决定如何整改。</h2><p>规则引擎只读检查转换成品或不可变设计草案。证据不足与规则通过分开显示，人工判定不会覆盖机器原结论。</p></div>
      {review ? <span className="review-run-id"><FileSearch size={13} />{review.review_run_id}</span> : null}
    </div>

    <div className="review-target">
      <label><span>审查对象</span><select value={targetType} onChange={(event) => setTargetType(event.target.value)}><option value="CONVERSION">当前转换成品</option><option value="DESIGN_VERSION">不可变设计草案</option></select></label>
      {targetType === 'DESIGN_VERSION' ? <label><span>设计版本</span><input list="review-design-versions" value={versionId} onChange={(event) => setVersionId(event.target.value)} placeholder="输入版本 ID" /><datalist id="review-design-versions">{versions.map((version) => <option key={version.version_id} value={version.version_id} />)}</datalist></label> : null}
      <button className="review-run" type="button" onClick={runAnalysis} disabled={Boolean(busy)}>{busy === 'analyze' ? <><LoaderCircle className="spin" size={15} />正在审查…</> : <><RefreshCw size={15} />{review ? '重新审查' : '开始智能审查'}</>}</button>
    </div>

    {error ? <p className="review-alert" role="alert"><AlertTriangle size={15} />{error}</p> : null}
    {notice ? <p className="review-notice" role="status"><CheckCircle2 size={15} />{notice}</p> : null}
    {busy === 'loading' ? <div className="review-loading" role="status"><LoaderCircle className="spin" /><p>正在读取智能审查状态…</p></div> : null}

    {review ? <>
      <div className="review-status-grid">
        {STATUS_ORDER.map((status) => <button type="button" className={`status-${status.toLowerCase()} ${statusFilter === status ? 'active' : ''}`} key={status} onClick={() => { setStatusFilter(status); setVisibleLimit(60) }}><small>{STATUS_LABELS[status]}</small><b>{counts[status] || 0}</b><span>{status}</span></button>)}
      </div>
      <div className="review-quality-grid">
        <div><small>规则执行覆盖率</small><b>{percentage(review.metrics?.execution_coverage)}</b><span>不等于准确率</span></div>
        <div><small>问题可定位率</small><b>{percentage(review.metrics?.locatable_rate)}</b><span>具有对象引用</span></div>
        <div><small>人工判定进度</small><b>{percentage(review.metrics?.human_decision_progress)}</b><span>台账修订 {review.decision_revision}</span></div>
        <div><small>人工真值准确率</small><b>{review.metrics?.ground_truth_available ? percentage(review.metrics.accuracy) : '未提供'}</b><span>{review.metrics?.ground_truth_available ? `${review.metrics.denominator} 项 · 已冻结哈希` : '不作无依据宣称'}</span></div>
      </div>

      <div className="ground-truth-control"><div><b>冻结 Ground Truth</b><span>只接受与当前审查运行、数据哈希和规则版本一致的人工标注清单。</span></div><label>{busy === 'ground-truth' ? '正在校验…' : '选择冻结清单'}<input type="file" accept=".json,application/json" disabled={Boolean(busy)} onChange={(event) => importGroundTruth(event.target.files?.[0])} /></label>{review.metrics?.ground_truth_sha256 ? <code>{review.metrics.ground_truth_sha256}</code> : null}</div>

      <div className="review-rule-strip" aria-label="规则执行矩阵">{review.evaluations.map((item) => <span title={`${item.title} · ${STATUS_LABELS[item.status]}`} className={`status-${item.status.toLowerCase()}`} key={item.rule_id}><b>{item.rule_id}</b><small>{item.status}</small></span>)}</div>

      <div className="review-section-title"><div><small>FINDINGS · EVIDENCE · REMEDIATION</small><h3>问题证据与人工判定</h3></div><span>{filteredFindings.length} / {findings.length} FINDINGS</span></div>
      <div className="review-filters">
        <select aria-label="状态筛选" value={statusFilter} onChange={(event) => { setStatusFilter(event.target.value); setVisibleLimit(60) }}><option value="ACTIONABLE">默认：需处理</option><option value="ALL">全部状态</option>{STATUS_ORDER.map((status) => <option value={status} key={status}>{STATUS_LABELS[status]}</option>)}</select>
        <select aria-label="类别筛选" value={categoryFilter} onChange={(event) => setCategoryFilter(event.target.value)}><option value="ALL">全部类别</option>{categories.map((value) => <option value={value} key={value}>{value}</option>)}</select>
        <select aria-label="严重度筛选" value={severityFilter} onChange={(event) => setSeverityFilter(event.target.value)}><option value="ALL">全部严重度</option>{severities.map((value) => <option value={value} key={value}>{value}</option>)}</select>
        <select aria-label="图层筛选" value={layerFilter} onChange={(event) => setLayerFilter(event.target.value)}><option value="ALL">全部图层</option>{layers.map((value) => <option value={value} key={value}>{value}</option>)}</select>
        <input aria-label="搜索审查问题" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索规则、对象或描述" />
      </div>

      <div className="review-findings">{filteredFindings.slice(0, visibleLimit).map((finding) => <ReviewFindingCard finding={finding} decision={review.latest_decisions} busy={busy} onDecide={prepareDecision} key={finding.finding_id} />)}{!filteredFindings.length ? <p className="review-zero"><CircleHelp size={18} />当前筛选条件下没有问题记录。规则通过情况请查看上方规则矩阵。</p> : null}</div>
      {visibleLimit < filteredFindings.length ? <button className="review-more" type="button" onClick={() => setVisibleLimit((value) => value + 60)}>再显示 60 项</button> : null}

      {pendingFinding ? <div className="review-decision-panel" role="dialog" aria-label="记录人工判定"><ShieldAlert size={20} /><div><b>{pendingFinding.rule_id} · {pendingFinding.finding_id}</b><span>人工判定作为独立台账追加，不会将规则 FAIL 改写为 PASS。</span></div><label><span>判定</span><select value={decision} onChange={(event) => setDecision(event.target.value)}>{Object.entries(DECISION_LABELS).map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label><label><span>复核人</span><input value={actor} onChange={(event) => setActor(event.target.value)} /></label><label className="review-reason"><span>依据</span><input value={reason} onChange={(event) => setReason(event.target.value)} /></label><button type="button" onClick={submitDecision} disabled={Boolean(busy)}>确认写入</button><button type="button" className="review-cancel" onClick={() => setPendingFinding(null)}>取消</button></div> : null}

      <SoftInsightPanel jobId={jobId} review={review} onReview={setReview} onInspect={(item) => {
        setStatusFilter('ALL'); setCategoryFilter('ALL'); setSeverityFilter('ALL'); setLayerFilter('ALL');
        setQuery(item.rule_refs[0] || ''); setVisibleLimit(60)
        document.querySelector('.review-filters')?.scrollIntoView({behavior: 'smooth', block: 'center'})
      }} />

      <div className="review-artifacts"><span>审查产物</span>{Object.entries(review.artifacts || {}).map(([name, path]) => <a key={name} href={fileUrl(jobId, path)} target="_blank" rel="noreferrer"><ExternalLink size={13} />{name.toUpperCase()}</a>)}</div>
    </> : busy !== 'loading' ? <div className="review-empty"><FileSearch size={28} /><h3>尚未建立独立审查批次</h3><p>点击“开始智能审查”后，将生成 17 条规则的逐条状态、可定位问题、整改建议与独立下载产物。</p></div> : null}
    <PushpkReviewPanel />
  </BorderGlow>
}

export default function ReviewWorkbench({ jobId, initialReview = null }) {
  return <ReviewWorkbenchSession key={jobId} jobId={jobId} initialReview={initialReview} />
}

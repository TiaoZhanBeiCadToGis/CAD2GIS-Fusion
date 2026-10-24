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
  FAIL: 'Violation found',
  UNVERIFIABLE: 'Insufficient evidence',
  ERROR: 'Rule error',
  PASS: 'Passed',
  NOT_APPLICABLE: 'Not applicable',
}
const DECISION_LABELS = {
  CONFIRMED: 'Confirm finding',
  FALSE_POSITIVE: 'Mark false positive',
  RESOLVED: 'Mark resolved',
  NEEDS_INFORMATION: 'Needs information',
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
      <span className="review-finding-title"><b>{finding.summary}</b><small>{finding.layer || 'Job level'} / {finding.feature_refs.length} object references</small></span>
      <em>{STATUS_LABELS[finding.status] || finding.status}</em>
    </summary>
    <div className="review-finding-detail">
      <div className="review-evidence-grid">
        <div><span>Object references</span><code>{finding.feature_refs.join('\n') || 'No spatial object references'}</code></div>
        <div><span>Rule sources</span><code>{finding.source_references.join('\n')}</code></div>
        <div><span>Expected</span><code>{jsonText(finding.expected)}</code></div>
        <div><span>Actual</span><code>{jsonText(finding.actual)}</code></div>
      </div>
      {finding.evidence?.length > 0 ? <details className="review-raw-evidence"><summary>Show original evidence</summary><code>{jsonText(finding.evidence)}</code></details> : null}
      <p className="review-remediation"><b>Recommended action</b><span>{finding.remediation}</span></p>
      {latest ? <p className="review-latest-decision"><CheckCircle2 size={14} /><span>Latest human decision: <b>{DECISION_LABELS[latest.decision] || latest.decision}</b> / {latest.actor} / {latest.reason}</span></p> : null}
      <button type="button" disabled={Boolean(busy)} onClick={() => onDecide(finding)}>{busy === finding.finding_id ? 'Saving…' : latest ? 'Update decision' : 'Record human decision'}</button>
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
      setNotice(`Frozen ground truth validated. Accuracy denominator: ${result.metrics.denominator}.`)
    } catch (requestError) {
      setError(requestError.message || 'Ground-truth validation failed.')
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
        setError(requestError?.message || 'Unable to load review status.')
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
        setError(requestError?.message || 'Unable to load design versions.')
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
      setError('Select or enter an immutable design draft version.')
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
      setNotice(`Completed ${result.evaluations.length} rule evaluations. Source GIS delivery is unchanged.`)
    } catch (requestError) {
      setError(requestError.message || 'Review failed.')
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
      setError('Enter the reviewer and the evidence for this decision.')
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
      setNotice(`Recorded "${DECISION_LABELS[decision]}". The original rule result is retained.`)
    } catch (requestError) {
      if (requestError.code === 'REVIEW_REVISION_CONFLICT') {
        try {
          const current = await getReview(jobId)
          setReview(current)
          setPendingFinding(null)
          setNotice('The review log changed elsewhere. The latest revision is loaded; please submit the decision again.')
        } catch (refreshError) {
          setError(refreshError.message || requestError.message)
        }
      } else {
        setError(requestError.message || 'Unable to save the decision.')
      }
    } finally {
      setBusy('')
    }
  }

  const counts = review?.metrics?.status_counts || {}

  return <BorderGlow as="section" className="review-workbench" data-scene-card>
    <div className="review-head">
      <div><span className="page-kicker">RULE CHECKS AND HUMAN REVIEW</span><h2>Review the evidence. Decide the next action.</h2><p>Run read-only checks on a conversion or immutable design draft. Evidence gaps remain distinct from passes, and human decisions retain the original rule results.</p></div>
      {review ? <span className="review-run-id"><FileSearch size={13} />{review.review_run_id}</span> : null}
    </div>

    <div className="review-target">
      <label><span>Review target</span><select value={targetType} onChange={(event) => setTargetType(event.target.value)}><option value="CONVERSION">Current conversion</option><option value="DESIGN_VERSION">Immutable design draft</option></select></label>
      {targetType === 'DESIGN_VERSION' ? <label><span>Design version</span><input list="review-design-versions" value={versionId} onChange={(event) => setVersionId(event.target.value)} placeholder="Enter a version ID" /><datalist id="review-design-versions">{versions.map((version) => <option key={version.version_id} value={version.version_id} />)}</datalist></label> : null}
      <button className="review-run" type="button" onClick={runAnalysis} disabled={Boolean(busy)}>{busy === 'analyze' ? <><LoaderCircle className="spin" size={15} />Reviewing…</> : <><RefreshCw size={15} />{review ? 'Run review again' : 'Run engineering review'}</>}</button>
    </div>

    {error ? <p className="review-alert" role="alert"><AlertTriangle size={15} />{error}</p> : null}
    {notice ? <p className="review-notice" role="status"><CheckCircle2 size={15} />{notice}</p> : null}
    {busy === 'loading' ? <div className="review-loading" role="status"><LoaderCircle className="spin" /><p>Loading review status…</p></div> : null}

    {review ? <>
      <div className="review-status-grid">
        {STATUS_ORDER.map((status) => <button type="button" className={`status-${status.toLowerCase()} ${statusFilter === status ? 'active' : ''}`} key={status} onClick={() => { setStatusFilter(status); setVisibleLimit(60) }}><small>{STATUS_LABELS[status]}</small><b>{counts[status] || 0}</b><span>{status}</span></button>)}
      </div>
      <div className="review-quality-grid">
        <div><small>Rule execution coverage</small><b>{percentage(review.metrics?.execution_coverage)}</b><span>Separate from accuracy</span></div>
        <div><small>Locatable findings</small><b>{percentage(review.metrics?.locatable_rate)}</b><span>With object references</span></div>
        <div><small>Human review progress</small><b>{percentage(review.metrics?.human_decision_progress)}</b><span>Log revision {review.decision_revision}</span></div>
        <div><small>Ground-truth accuracy</small><b>{review.metrics?.ground_truth_available ? percentage(review.metrics.accuracy) : 'Not provided'}</b><span>{review.metrics?.ground_truth_available ? `${review.metrics.denominator} items / Frozen hash` : 'Requires labelled ground truth'}</span></div>
      </div>

      <div className="ground-truth-control"><div><b>Frozen ground truth</b><span>Accepts annotations matching this review run, data hash and rule version.</span></div><label>{busy === 'ground-truth' ? 'Validating…' : 'Choose frozen manifest'}<input type="file" accept=".json,application/json" disabled={Boolean(busy)} onChange={(event) => importGroundTruth(event.target.files?.[0])} /></label>{review.metrics?.ground_truth_sha256 ? <code>{review.metrics.ground_truth_sha256}</code> : null}</div>

      <div className="review-rule-strip" aria-label="Rule execution matrix">{review.evaluations.map((item) => <span title={`${item.title} / ${STATUS_LABELS[item.status]}`} className={`status-${item.status.toLowerCase()}`} key={item.rule_id}><b>{item.rule_id}</b><small>{item.status}</small></span>)}</div>

      <div className="review-section-title"><div><small>FINDINGS, EVIDENCE AND ACTIONS</small><h3>Finding evidence and decisions</h3></div><span>{filteredFindings.length} / {findings.length} FINDINGS</span></div>
      <div className="review-filters">
        <select aria-label="Filter by status" value={statusFilter} onChange={(event) => { setStatusFilter(event.target.value); setVisibleLimit(60) }}><option value="ACTIONABLE">Action required</option><option value="ALL">All statuses</option>{STATUS_ORDER.map((status) => <option value={status} key={status}>{STATUS_LABELS[status]}</option>)}</select>
        <select aria-label="Filter by category" value={categoryFilter} onChange={(event) => setCategoryFilter(event.target.value)}><option value="ALL">All categories</option>{categories.map((value) => <option value={value} key={value}>{value}</option>)}</select>
        <select aria-label="Filter by severity" value={severityFilter} onChange={(event) => setSeverityFilter(event.target.value)}><option value="ALL">All severities</option>{severities.map((value) => <option value={value} key={value}>{value}</option>)}</select>
        <select aria-label="Filter by layer" value={layerFilter} onChange={(event) => setLayerFilter(event.target.value)}><option value="ALL">All layers</option>{layers.map((value) => <option value={value} key={value}>{value}</option>)}</select>
        <input aria-label="Search findings" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search rules, objects or descriptions" />
      </div>

      <div className="review-findings">{filteredFindings.slice(0, visibleLimit).map((finding) => <ReviewFindingCard finding={finding} decision={review.latest_decisions} busy={busy} onDecide={prepareDecision} key={finding.finding_id} />)}{!filteredFindings.length ? <p className="review-zero"><CircleHelp size={18} />No findings match these filters. Check the rule matrix above for passing evaluations.</p> : null}</div>
      {visibleLimit < filteredFindings.length ? <button className="review-more" type="button" onClick={() => setVisibleLimit((value) => value + 60)}>Show 60 more</button> : null}

      {pendingFinding ? <div className="review-decision-panel" role="dialog" aria-label="Record human decision"><ShieldAlert size={20} /><div><b>{pendingFinding.rule_id} / {pendingFinding.finding_id}</b><span>Your decision is appended to a separate review log. It does not change a rule FAIL to PASS.</span></div><label><span>Decision</span><select value={decision} onChange={(event) => setDecision(event.target.value)}>{Object.entries(DECISION_LABELS).map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label><label><span>Reviewer</span><input value={actor} onChange={(event) => setActor(event.target.value)} /></label><label className="review-reason"><span>Evidence</span><input value={reason} onChange={(event) => setReason(event.target.value)} /></label><button type="button" onClick={submitDecision} disabled={Boolean(busy)}>Save decision</button><button type="button" className="review-cancel" onClick={() => setPendingFinding(null)}>Cancel</button></div> : null}

      <SoftInsightPanel jobId={jobId} review={review} onReview={setReview} onInspect={(item) => {
        setStatusFilter('ALL'); setCategoryFilter('ALL'); setSeverityFilter('ALL'); setLayerFilter('ALL');
        setQuery(item.rule_refs[0] || ''); setVisibleLimit(60)
        document.querySelector('.review-filters')?.scrollIntoView({behavior: 'smooth', block: 'center'})
      }} />

      <div className="review-artifacts"><span>Review artifacts</span>{Object.entries(review.artifacts || {}).map(([name, path]) => <a key={name} href={fileUrl(jobId, path)} target="_blank" rel="noreferrer"><ExternalLink size={13} />{name.toUpperCase()}</a>)}</div>
    </> : busy !== 'loading' ? <div className="review-empty"><FileSearch size={28} /><h3>No review run yet</h3><p>Run engineering review to generate rule statuses, locatable findings, recommended actions and downloadable review artifacts.</p></div> : null}
    <PushpkReviewPanel />
  </BorderGlow>
}

export default function ReviewWorkbench({ jobId, initialReview = null }) {
  return <ReviewWorkbenchSession key={jobId} jobId={jobId} initialReview={initialReview} />
}

import { useMemo, useState } from 'react'
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  Info,
  LoaderCircle,
  MessageSquareCheck,
} from 'lucide-react'
import { decideSoftInsight, generateSoftInsights } from '../api'

const DECISIONS = {
  CONFIRMED: 'Confirm recommendation',
  MODIFIED: 'Adopt with changes',
  REJECTED: 'Reject',
  NEEDS_INFORMATION: 'Needs information',
}

export default function SoftInsightPanel({ jobId, review, onReview, onInspect }) {
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [actor, setActor] = useState('')
  const [reason, setReason] = useState('')
  const [decision, setDecision] = useState('CONFIRMED')

  const insightRun = review?.soft_insights
  const latest = useMemo(() => {
    const index = new Map()
    for (const entry of review?.soft_insight_decisions || []) index.set(entry.insight_id, entry)
    return index
  }, [review?.soft_insight_decisions])

  async function generate() {
    setBusy('generate')
    setError('')
    setNotice('')
    try {
      const result = await generateSoftInsights(jobId, { model: 'server' })
      onReview(result)
      setNotice(`The online agent generated ${result.soft_insights?.items?.length || 0} analyses. Inspect the objects and record your review decisions.`)
    } catch (requestError) {
      setError(requestError.message || 'Unable to analyze findings.')
    } finally {
      setBusy('')
    }
  }

  async function decide(insightId) {
    if (!actor.trim() || !reason.trim()) {
      setError('Enter the reviewer and evidence for the decision.')
      return
    }
    setBusy(insightId)
    setError('')
    setNotice('')
    try {
      const result = await decideSoftInsight(jobId, insightId, {
        decision,
        actor: actor.trim(),
        reason: reason.trim(),
        expected_revision: review.soft_insight_decision_revision || 0,
      })
      onReview(result)
      setNotice('Your feedback is saved in the review log.')
    } catch (requestError) {
      setError(requestError.message || 'Unable to save analysis feedback.')
    } finally {
      setBusy('')
    }
  }

  return <section className="soft-insights" aria-labelledby="soft-insight-title">
    <div className="soft-insight-head">
      <div><small>FROM FINDINGS TO RECOMMENDATIONS</small><h3 id="soft-insight-title"><Bot size={18} />Agent issue analysis</h3><p>Group recurring findings, explain their impact and prioritize evidence checks. Record reviewed recommendations alongside the original results.</p></div>
      <button type="button" onClick={generate} disabled={Boolean(busy)}>{busy === 'generate' ? <><LoaderCircle className="spin" size={14} />Analyzing…</> : 'Analyze issues and priorities'}</button>
    </div>
    {error ? <p className="soft-insight-error" role="alert"><AlertTriangle size={14} />{error}</p> : null}
    {notice ? <p className="soft-insight-notice" role="status"><CheckCircle2 size={14} />{notice}</p> : null}
    {insightRun ? <>
      <div className="soft-insight-meta"><span>{insightRun.telemetry?.model || insightRun.model} / {insightRun.telemetry?.cache_hit ? 'Reused verified analysis cache' : 'Model called'}</span><span>{insightRun.telemetry?.analyzed_families ?? '—'} issue categories</span><span>{insightRun.items.length} recommendations</span><span>Feedback revision {review.soft_insight_decision_revision || 0}</span></div>
      <div className="soft-insight-controls"><label><span>Decision</span><select value={decision} onChange={(event) => setDecision(event.target.value)}>{Object.entries(DECISIONS).map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label><label><span>Reviewer</span><input value={actor} onChange={(event) => setActor(event.target.value)} /></label><label><span>Evidence</span><input value={reason} onChange={(event) => setReason(event.target.value)} /></label></div>
      <div className="soft-insight-list">{insightRun.items.map((item) => {
        const disposition = latest.get(item.insight_id)
        return <article key={item.insight_id}>
          <header><span><Info size={13} />{item.status}</span><em>Agent recommendation / Review required</em></header>
          <h4>{item.summary}</h4><p>{item.rationale}</p>
          {onInspect && <button type="button" onClick={() => onInspect(item)}>Inspect related findings and evidence</button>}
          <dl><div><dt>Findings</dt><dd>{item.finding_refs.join(' / ')}</dd></div><div><dt>Representative objects</dt><dd>{item.object_refs.join(' / ')}</dd></div><div><dt>References</dt><dd>{item.standard_refs.length ? item.standard_refs.join(' / ') : 'No applicable standard evidence; data-quality recommendation only'}</dd></div></dl>
          {disposition ? <p className="soft-insight-decision"><MessageSquareCheck size={13} />{DECISIONS[disposition.decision]} / {disposition.actor} / {disposition.reason}</p> : <button type="button" disabled={Boolean(busy)} onClick={() => decide(item.insight_id)}>{busy === item.insight_id ? 'Saving…' : `Save: ${DECISIONS[decision]}`}</button>}
        </article>
      })}</div>
    </> : <p className="soft-insight-empty">Run rule checks first. The online agent can then analyze the findings, reference excerpts and missing evidence.</p>}
  </section>
}

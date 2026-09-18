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
  CONFIRMED: '确认建议',
  MODIFIED: '调整后采用',
  REJECTED: '不采纳',
  NEEDS_INFORMATION: '待补资料',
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
      const result = await generateSoftInsights(jobId, { model: 'qwen3:4b' })
      onReview(result)
      setNotice(`本地模型生成 ${result.soft_insights?.items?.length || 0} 条柔性建议；硬规则结论未改变。`)
    } catch (requestError) {
      setError(requestError.message || '柔性洞察生成失败。')
    } finally {
      setBusy('')
    }
  }

  async function decide(insightId) {
    if (!actor.trim() || !reason.trim()) {
      setError('请填写复核人和人工判定依据。')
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
      setNotice('人工反馈已写入 SoftInsight 独立日志。')
    } catch (requestError) {
      setError(requestError.message || '柔性洞察反馈写入失败。')
    } finally {
      setBusy('')
    }
  }

  return <section className="soft-insights" aria-labelledby="soft-insight-title">
    <div className="soft-insight-head">
      <div><small>资产入库 · 异常处理</small><h3 id="soft-insight-title"><Bot size={18} />AI 柔性审查洞察</h3><p>聚合重复问题，解释业务影响，给出证据核对与处理顺序。确认后的建议进入处理记录，原检查结果保留。</p></div>
      <button type="button" onClick={generate} disabled={Boolean(busy)}>{busy === 'generate' ? <><LoaderCircle className="spin" size={14} />模型分析中…</> : '生成柔性洞察'}</button>
    </div>
    {error ? <p className="soft-insight-error" role="alert"><AlertTriangle size={14} />{error}</p> : null}
    {notice ? <p className="soft-insight-notice" role="status"><CheckCircle2 size={14} />{notice}</p> : null}
    {insightRun ? <>
      <div className="soft-insight-meta"><span>{insightRun.model} · {insightRun.telemetry?.cache_hit ? '复用已验证推理缓存' : '已实际调用'}</span><span>{insightRun.telemetry?.analyzed_families ?? '—'} 类异常</span><span>{insightRun.items.length} 条建议</span><span>反馈修订 {review.soft_insight_decision_revision || 0}</span></div>
      <div className="soft-insight-controls"><label><span>判定</span><select value={decision} onChange={(event) => setDecision(event.target.value)}>{Object.entries(DECISIONS).map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label><label><span>复核人</span><input value={actor} onChange={(event) => setActor(event.target.value)} /></label><label><span>依据</span><input value={reason} onChange={(event) => setReason(event.target.value)} /></label></div>
      <div className="soft-insight-list">{insightRun.items.map((item) => {
        const disposition = latest.get(item.insight_id)
        return <article key={item.insight_id}>
          <header><span><Info size={13} />{item.status}</span><em>LOCAL_LLM · 待人工确认</em></header>
          <h4>{item.summary}</h4><p>{item.rationale}</p>
          {onInspect && <button type="button" onClick={() => onInspect(item)}>查看该类问题与处理证据</button>}
          <dl><div><dt>检查问题</dt><dd>{item.finding_refs.join(' · ')}</dd></div><div><dt>代表对象</dt><dd>{item.object_refs.join(' · ')}</dd></div><div><dt>参考资料</dt><dd>{item.standard_refs.length ? item.standard_refs.join(' · ') : '无适用规范证据，仅作数据质量处理建议'}</dd></div></dl>
          {disposition ? <p className="soft-insight-decision"><MessageSquareCheck size={13} />{DECISIONS[disposition.decision]} · {disposition.actor} · {disposition.reason}</p> : <button type="button" disabled={Boolean(busy)} onClick={() => decide(item.insight_id)}>{busy === item.insight_id ? '写入中…' : `${DECISIONS[decision]}并写入日志`}</button>}
        </article>
      })}</div>
    </> : <p className="soft-insight-empty">完成一次硬规则审查后，可让本地模型基于问题对象与规范片段补充柔性建议。</p>}
  </section>
}

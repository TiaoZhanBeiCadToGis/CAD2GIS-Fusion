import { useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  GitCompareArrows,
  LoaderCircle,
  RefreshCw,
  Route,
  Sparkles,
} from 'lucide-react'
import { generateAiScenarios, getAiRun, reviseAiRun } from '../api'

const EMPTY_ARRAY = []
const BLOCKER_HELP = {
  CAPACITY_PORT_EVIDENCE: '缺少可用端口证据：补充接入盒当前占用及剩余端口台账，标称总容量不能替代可用端口。',
  PREMISE_CONNECTION_MODE: '核验该用户的接入方式与当地设施类型。',
  SERVICE_ROOT_REACHABILITY: '核验从接入盒到上游服务根节点的真实光连接。',
  CONFLICTING_CARRIER_EVIDENCE: '承载属性相互矛盾：核对原 CAD 的设施类型、源子类型与杆路关联。',
  SUPPORTED_CARRIER_PATH: '缺少可追溯的承载路径：补充杆路、管道及端点连接证据后再生成方案。',
  BOITE_SUPPORT_RELATION: '缺少接入盒安装关系：核验 CODE_PTC 与实际杆位或手孔。',
  CONFIRMED_OUTPUT_CRS: '缺少已确认的坐标系，暂不能计算工程距离。',
  NO_EXECUTABLE_CANDIDATE: '当前证据未形成可执行候选，请先补齐所选接入对象的信息。',
}
const ROUTE_POLICIES = [
  ['REUSE_FIRST', '优先复用现网'],
  ['MIN_NEW_BUILD', '最少新建'],
  ['SHORTEST_VALID', '最短可行'],
  ['BALANCED', '综合平衡'],
]

function shortDigest(value) {
  return value ? `${value.slice(0, 12)}…${value.slice(-6)}` : '未记录'
}

function refList(values) {
  return values?.length ? values.join(' · ') : '无'
}

function AlternativeCard({ intent }) {
  return <article className="ai-alternative">
    <header><span>方案 {intent.alternative_rank}</span><em>{intent.task_kind}</em></header>
    <h4>{intent.route_policy}</h4>
    <p>{intent.rationale}</p>
    <dl>
      <div><dt>目标对象</dt><dd>{refList(intent.target_refs)}</dd></div>
      <div><dt>接入锚点</dt><dd>{refList(intent.anchor_refs)}</dd></div>
      <div><dt>途经对象</dt><dd>{refList(intent.via_refs)}</dd></div>
      <div><dt>适用参考资料</dt><dd>{intent.standard_refs?.length ? refList(intent.standard_refs) : '仅依据工程数据和项目约束，未作安全合规判定'}</dd></div>
    </dl>
    <div className="ai-benefits">
      {(intent.expected_benefits || EMPTY_ARRAY).map((item) => <span key={item}><CheckCircle2 size={12} />{item}</span>)}
      {(intent.risks || EMPTY_ARRAY).map((item) => <span className="risk" key={item}><AlertTriangle size={12} />{item}</span>)}
    </div>
  </article>
}

export default function AiDesignPlanner({
  jobId,
  design,
  selectedGapIds,
  actor,
  reason,
  onPlanned,
}) {
  const [run, setRun] = useState(null)
  const [model, setModel] = useState('qwen3:4b')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [anchorRefs, setAnchorRefs] = useState([])
  const [viaText, setViaText] = useState('')
  const [routePolicy, setRoutePolicy] = useState('REUSE_FIRST')
  const [adjustmentRevision, setAdjustmentRevision] = useState(0)

  const savedRunId = design?.ai_runs?.at(-1)?.run_id || ''
  useEffect(() => {
    if (!savedRunId || run?.run_id === savedRunId) return undefined
    const controller = new AbortController()
    getAiRun(jobId, savedRunId, { signal: controller.signal })
      .then((result) => {
        setRun(result)
        hydrateEditors(result)
      })
      .catch((requestError) => {
        if (requestError.name !== 'AbortError') setError(requestError.message)
      })
    return () => controller.abort()
  }, [jobId, run?.run_id, savedRunId])

  const facts = run?.evidence_packet?.fact_objects || EMPTY_ARRAY
  const factRefs = useMemo(
    () => facts.map((item) => item.object_ref).filter(Boolean),
    [facts],
  )
  const intents = run?.design_intents?.intents || EMPTY_ARRAY
  const standards = run?.retrieved_standards?.chunks || EMPTY_ARRAY
  const rounds = run?.constraint_feedback?.rounds || EMPTY_ARRAY
  const hardFailureCount = rounds.reduce(
    (count, round) => count + (round.hard_failures?.length || 0),
    0,
  )

  function hydrateEditors(nextRun) {
    const first = nextRun?.design_intents?.intents?.[0]
    setAnchorRefs(first?.anchor_refs || [])
    setViaText((first?.via_refs || []).join(', '))
    setRoutePolicy(first?.route_policy || 'REUSE_FIRST')
  }

  async function plan() {
    if (!selectedGapIds.length) {
      setError('请先在上方勾选至少一个工程缺口。')
      return
    }
    setBusy('plan')
    setError('')
    setNotice('')
    try {
      const result = await generateAiScenarios(jobId, {
        selected_gap_ids: selectedGapIds,
        model,
      })
      setRun(result)
      hydrateEditors(result)
      setAdjustmentRevision(0)
      await onPlanned(result)
      setNotice(result.status === 'COMPLETED'
        ? `本地模型已生成 ${result.scenario_ids.length} 个可复核方案。`
        : '模型已实际参与，但方案被硬约束阻断，不能进入发布。')
    } catch (requestError) {
      setError(requestError.message || 'AI 方案生成失败。')
    } finally {
      setBusy('')
    }
  }

  function toggleAnchor(ref) {
    setAnchorRefs((current) => current.includes(ref)
      ? current.filter((item) => item !== ref)
      : [...current, ref])
  }

  async function revise() {
    if (!run || !anchorRefs.length) {
      setError('重规划至少需要一个来自证据包的锚点。')
      return
    }
    const viaRefs = viaText.split(',').map((item) => item.trim()).filter(Boolean)
    const unknown = [...anchorRefs, ...viaRefs].filter((ref) => !factRefs.includes(ref))
    if (unknown.length) {
      setError(`以下引用不在证据包中：${unknown.join(', ')}`)
      return
    }
    setBusy('revise')
    setError('')
    setNotice('')
    try {
      const result = await reviseAiRun(jobId, run.run_id, {
        anchor_refs: anchorRefs,
        via_refs: viaRefs,
        route_policy: routePolicy,
        actor: actor.trim(),
        reason: reason.trim(),
        expected_revision: adjustmentRevision,
      })
      setRun(result)
      hydrateEditors(result)
      setAdjustmentRevision(result.user_adjustment?.revision || adjustmentRevision + 1)
      await onPlanned(result)
      setNotice('人工约束已进入独立日志，并已由本地模型重新规划。')
    } catch (requestError) {
      setError(requestError.message || 'AI 重规划失败。')
    } finally {
      setBusy('')
    }
  }

  return <section className="ai-planner" aria-labelledby="ai-planner-title">
    <div className="ai-planner-head">
      <div><small>LEVEL 3 · EVIDENCE-BOUND LOCAL MODEL</small><h3 id="ai-planner-title"><Sparkles size={19} />AI 方案规划</h3><p>模型负责提出设计意图；对象引用、几何生成和工程硬约束仍由确定性引擎控制。</p></div>
      <label><span>本地模型</span><select value={model} onChange={(event) => setModel(event.target.value)}><option value="qwen3:4b">qwen3:4b · 推荐</option><option value="qwen3:1.7b">qwen3:1.7b · 快速</option><option value="qwen3:8b">qwen3:8b · 深度</option></select></label>
    </div>
    <div className="ai-plan-action">
      <p><b>{selectedGapIds.length}</b><span>个缺口已选入证据包</span></p>
      <button type="button" onClick={plan} disabled={Boolean(busy) || !selectedGapIds.length}>{busy === 'plan' ? <><LoaderCircle className="spin" size={15} />本地模型规划中…</> : <><Bot size={15} />使用本地 AI 生成方案</>}</button>
    </div>
    {error ? <p className="ai-error" role="alert"><AlertTriangle size={14} />{error}<a href="/#intake">检查本地模型设置</a></p> : null}
    {notice ? <p className="ai-notice" role="status"><CheckCircle2 size={14} />{notice}</p> : null}

    {run ? <>
      <div className="ai-run-facts">
        <span className={run.actual_model_inference ? 'actual' : 'not-used'}>{run.actual_model_inference ? `${run.model} 已实际调用` : 'AI_NOT_USED'}</span>
        <span>{run.status}</span><span>运行 {run.run_id}</span><span>模型摘要 {shortDigest(run.model_digest)}</span><span>知识索引 {shortDigest(run.knowledge_index_digest)}</span>
      </div>
      <div className="ai-evidence-summary">
        <div><small>事实对象</small><b>{facts.length}</b></div><div><small>规范片段</small><b>{standards.length}</b></div><div><small>模型方案</small><b>{intents.length}</b></div><div><small>AI 修订轮次</small><b>{run.revision_count || 0}</b></div><div className={hardFailureCount ? 'blocked' : ''}><small>硬约束阻断</small><b>{hardFailureCount}</b></div>
      </div>

      <div className="ai-section-title"><GitCompareArrows size={17} /><div><small>ALTERNATIVES</small><h4>方案差异对比</h4></div></div>
      <div className="ai-alternatives">{intents.map((intent) => <AlternativeCard intent={intent} key={intent.intent_id} />)}</div>

      {standards.length > 0 && <details className="ai-standards"><summary>参考原文与页码 · {standards.length}（适用性需核验）</summary><div>{standards.slice(0, 8).map((chunk) => <article key={chunk.chunk_id}><header><b>{chunk.document_title}</b><span>第 {chunk.page_start}{chunk.page_end !== chunk.page_start ? `–${chunk.page_end}` : ''} 页</span></header><p>{chunk.text}</p></article>)}</div></details>}

        {rounds.length ? <details className="ai-rounds"><summary>模型修订与硬约束反馈 · {rounds.length} 轮</summary><pre>{JSON.stringify(rounds, null, 2)}</pre></details> : null}
        {run.status === 'BLOCKED' && <div className="ai-rounds" role="status"><h4>继续设计前，需要补充的证据</h4><ul>{[...new Set(rounds.flatMap(round => (round.hard_failures || []).map(item => item.code)))].map(code => <li key={code}>{BLOCKER_HELP[code] || `核验 ${code} 所需的源图证据，详见约束反馈。`}</li>)}</ul><p>资料缺失已停止自动重试。补充证据后再生成新方案；本轮没有写入正式资产。</p></div>}

      <div className="ai-adjustment">
        <div><Route size={18} /><span><b>基于原证据重新约束</b><small>只能选择服务端证据包已有对象；不能填写新坐标、容量或业务编码。</small></span></div>
        <label><span>接入锚点</span><div className="ai-ref-options">{factRefs.map((ref) => <button type="button" aria-pressed={anchorRefs.includes(ref)} onClick={() => toggleAnchor(ref)} key={ref}>{ref}</button>)}</div></label>
        <label><span>途经对象（逗号分隔）</span><input value={viaText} onChange={(event) => setViaText(event.target.value)} placeholder="从上方证据引用中选择" /></label>
        <label><span>路由策略</span><select value={routePolicy} onChange={(event) => setRoutePolicy(event.target.value)}>{ROUTE_POLICIES.map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label>
        <button type="button" onClick={revise} disabled={Boolean(busy) || !run.actual_model_inference}>{busy === 'revise' ? <><LoaderCircle className="spin" size={14} />重新计算中…</> : <><RefreshCw size={14} />按人工约束重新规划</>}</button>
      </div>

      <button className="ai-handoff" type="button" disabled={run.status !== 'COMPLETED' || !run.scenario_ids?.length} onClick={() => onPlanned(run)}>{run.status === 'COMPLETED' ? '转入下方候选审批' : '硬约束未通过，禁止转入发布'}</button>
    </> : null}
  </section>
}

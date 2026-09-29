import { useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle,
  Check,
  CircleDot,
  FileCheck2,
  GitFork,
  LoaderCircle,
  Network,
  ScanSearch,
} from 'lucide-react'
import BorderGlow from './BorderGlow'
import AiDesignPlanner from './AiDesignPlanner'
import ExperimentalDesignPanel from './ExperimentalDesignPanel'
import {
  analyzeDesign,
  createDesignVersion,
  decideDesignGap,
  fileUrl,
  generateDesignScenario,
  getDesign,
  reviewDesignCandidate,
} from '../api'

const GAP_LABELS = {
  SUSPECT_CABLE: '存疑线缆',
  UNCONNECTED_PREMISE: '待确认接入范围',
  UNRESOLVED_SERVICE_RELATION: '待确认服务关系',
  INPUT_EVIDENCE_GAP: '输入证据缺口',
}

const GAP_SUMMARIES = {
  SUSPECT_CABLE: '线缆存在待核状态，需先核验原始走线与连接证据。',
  UNCONNECTED_PREMISE: '已有关联接入盒，源图未提供明确入户线；请先确认是否属于本次设计范围。',
}

const STATUS_LABELS = {
  PENDING: '待判定',
  CONFIRMED_VALID: '确认有效',
  EXCLUDED: '排除',
  NEEDS_INFORMATION: '待补资料',
  CANDIDATE: '候选',
  REVIEWED: '已复核',
  APPROVED: '已采纳',
  REJECTED: '已拒绝',
  PUBLISHED: '已发布',
}

const STAGES = ['识别复用与待核项', '逐项确认', 'AI 方案规划', '生成设计候选', '候选审批', '生成新版本']
const REVIEW_ACTION_LABELS = {
  ACCEPT: '采纳',
  REJECT: '拒绝',
  NEEDS_INFORMATION: '待补资料',
  MODIFY: '修改',
  UNDO: '撤销',
}
const EMPTY_GAPS = []

function candidateList(scenario) {
  return [...(scenario?.candidate_objects || []), ...(scenario?.candidate_relations || [])]
}

function blockingConstraintCount(candidate) {
  return (candidate.constraint_results || []).filter((item) => (
    item.hard_constraint && ['FAIL', 'UNVERIFIABLE', 'ERROR'].includes(item.status)
  )).length
}

function DesignWorkbenchSession({ jobId }) {
  const [design, setDesign] = useState(null)
  const [activeScenario, setActiveScenario] = useState(null)
  const [reviewSession, setReviewSession] = useState(null)
  const [selectedGapIds, setSelectedGapIds] = useState([])
  const [selectedCandidateIds, setSelectedCandidateIds] = useState([])
  const [editingCandidateId, setEditingCandidateId] = useState('')
  const [candidateEdits, setCandidateEdits] = useState({})
  const [gapFilter, setGapFilter] = useState('ALL')
  const [visibleLimit, setVisibleLimit] = useState(40)
  const [visibleCandidateLimit, setVisibleCandidateLimit] = useState(40)
  const [actor, setActor] = useState('')
  const [reason, setReason] = useState('')
  const [reviewPreview, setReviewPreview] = useState(null)
  const [busy, setBusy] = useState('loading')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    let cancelled = false
    getDesign(jobId, { signal: controller.signal })
      .then((summary) => {
        if (cancelled) return
        setDesign(summary)
        const saved = summary.scenarios?.at(-1)
        const scenario = saved?.current_scenario || null
        setActiveScenario(scenario)
        setReviewSession(saved?.review_session || null)
        setSelectedCandidateIds(candidateList(scenario)
          .filter((candidate) => candidate.design_status === 'APPROVED')
          .map((candidate) => candidate.candidate_id))
      })
      .catch((requestError) => {
        if (!cancelled && requestError.name !== 'AbortError' && requestError.status !== 404) {
          setError(requestError.message)
        }
      })
      .finally(() => {
        if (!cancelled) setBusy('')
      })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [jobId])

  const gaps = design?.gaps || EMPTY_GAPS
  const filteredGaps = useMemo(
    () => gaps.filter((gap) => gapFilter === 'ALL' || gap.kind === gapFilter),
    [gapFilter, gaps],
  )
  const selectedSet = useMemo(() => new Set(selectedGapIds), [selectedGapIds])
  const selectedCandidates = useMemo(
    () => new Set(selectedCandidateIds),
    [selectedCandidateIds],
  )
  const candidates = candidateList(activeScenario)
  const approvedCandidate = candidates.some((candidate) => candidate.design_status === 'APPROVED')
  const completedStage = design?.version_count
    ? 6
    : approvedCandidate
      ? 5
    : candidates.length
      ? 4
      : design?.ai_run_count
        ? 3
      : design?.gap_decision_count
        ? 2
      : design?.scenario_count
        ? 4
        : design
          ? 1
          : 0

  async function execute(key, operation) {
    setBusy(key)
    setError('')
    setNotice('')
    try {
      await operation()
    } catch (requestError) {
      if (['REVIEW_REVISION_CONFLICT', 'REVIEW_JOURNAL_CONFLICT'].includes(requestError.code)) {
        setReviewPreview(null)
        try {
          const refreshed = await getDesign(jobId)
          restoreSummary(refreshed, activeScenario?.scenario_id)
          setNotice('候选审批状态已被其他操作更新，已重新加载最新修订；请重新预览。')
          return
        } catch (refreshError) {
          setError(refreshError.message || requestError.message)
          return
        }
      }
      setError(requestError.message || '操作失败，请检查输入后重试。')
    } finally {
      setBusy('')
    }
  }

  function activateSavedScenario(saved) {
    const scenario = saved?.current_scenario || null
    setActiveScenario(scenario)
    setReviewSession(saved?.review_session || null)
    setSelectedCandidateIds(candidateList(scenario)
      .filter((candidate) => candidate.design_status === 'APPROVED')
      .map((candidate) => candidate.candidate_id))
    setReviewPreview(null)
    setEditingCandidateId('')
    setVisibleCandidateLimit(40)
  }

  function restoreSummary(summary, preferredScenarioId) {
    setDesign(summary)
    const saved = summary.scenarios?.find(
      (item) => item.scenario_id === preferredScenarioId,
    ) || summary.scenarios?.at(-1)
    activateSavedScenario(saved || null)
  }

  function toggleGap(gapId) {
    setSelectedGapIds((current) => current.includes(gapId)
      ? current.filter((item) => item !== gapId)
      : [...current, gapId])
  }

  function toggleCandidate(candidateId) {
    setSelectedCandidateIds((current) => current.includes(candidateId)
      ? current.filter((item) => item !== candidateId)
      : [...current, candidateId])
  }

  function startAnalysis() {
    execute('analyze', async () => {
      const summary = await analyzeDesign(jobId)
      restoreSummary(summary, activeScenario?.scenario_id)
      setNotice(`已扫描 ${summary.total_gaps} 个设计待核项；源 GIS 成品未被修改。`)
    })
  }

  function recordDecision(gap, status) {
    if (!actor.trim() || !reason.trim()) {
      setError('请先填写复核人和判定依据。')
      return
    }
    execute(`gap:${gap.gap_id}`, async () => {
      const summary = await decideDesignGap(jobId, gap.gap_id, {
        status,
        actor: actor.trim(),
        reason: reason.trim(),
        ...(status === 'NEEDS_INFORMATION' ? { missing_information: [reason.trim()] } : {}),
      })
      setDesign(summary)
      setActiveScenario(null)
      setReviewSession(null)
      setSelectedCandidateIds([])
      setReviewPreview(null)
      setNotice(`${GAP_LABELS[gap.kind] || gap.kind} 已记录为“${STATUS_LABELS[status]}”。`)
    })
  }

  function generateScenario(kind, mode) {
    const gapIds = gaps
      .filter((gap) => gap.kind === kind && selectedSet.has(gap.gap_id))
      .map((gap) => gap.gap_id)
    if (!gapIds.length) {
      setError(`请至少选择一个“${GAP_LABELS[kind]}”缺口。`)
      return
    }
    execute(`scenario:${kind}`, async () => {
      const response = await generateDesignScenario(jobId, {
        mode,
        selected_gap_ids: gapIds,
      })
      restoreSummary(response, response.generated_scenario.scenario_id)
      setNotice(`已生成 ${response.generated_scenario.candidate_objects.length + response.generated_scenario.candidate_relations.length} 个候选项，尚未写回成品。`)
    })
  }

  async function handleAiPlanned(aiRun) {
    const refreshed = await getDesign(jobId)
    restoreSummary(refreshed, aiRun.scenario_ids?.[0])
  }

  function previewCandidate(candidate, action) {
    if (!actor.trim() || !reason.trim()) {
      setError('请先填写复核人和候选审批依据。')
      return
    }
    let proposedChanges
    if (action === 'MODIFY') {
      try {
        proposedChanges = JSON.parse(candidateEdits[candidate.candidate_id] || '')
      } catch {
        setError('候选修改必须是有效的 JSON 对象。')
        return
      }
      if (!proposedChanges || Array.isArray(proposedChanges) || typeof proposedChanges !== 'object' || !Object.keys(proposedChanges).length) {
        setError('候选修改必须是非空 JSON 对象。')
        return
      }
    }
    const undoable = reviewSession?.undoable_decisions?.[activeScenario.scenario_id]
    const request = {
      operation: 'PREVIEW',
      scenario_id: activeScenario.scenario_id,
      candidate_id: candidate.candidate_id,
      action,
      actor: actor.trim(),
      reason: reason.trim(),
      expected_input_version: activeScenario.input_version,
      expected_rule_version: activeScenario.rule_version,
      ...(action === 'MODIFY' ? { proposed_changes: proposedChanges } : {}),
      ...(action === 'NEEDS_INFORMATION' ? {
        missing_information: [reason.trim()],
        responsible_role: actor.trim(),
      } : {}),
      ...(action === 'UNDO' ? { decision_id: undoable?.decision_id } : {}),
    }
    execute(`preview:${candidate.candidate_id}`, async () => {
      const response = await reviewDesignCandidate(jobId, request)
      setDesign(response)
      setReviewPreview({
        candidateId: candidate.candidate_id,
        action,
        request,
        revision: response.review_result.revision,
      })
      setNotice('预览已通过约束检查；确认提交后才会写入候选审批日志。')
    })
  }

  function applyPreview() {
    if (!reviewPreview) return
    execute(`apply:${reviewPreview.candidateId}`, async () => {
      const response = await reviewDesignCandidate(jobId, {
        ...reviewPreview.request,
        operation: 'APPLY',
        expected_revision: reviewPreview.revision,
      })
      restoreSummary(response, response.review_result.scenario_id)
      setNotice('候选审批决定已写入版本锁定日志，可继续逐项处理或生成部分采纳版本。')
    })
  }

  function createVersion() {
    if (!selectedCandidateIds.length) {
      setError('请勾选至少一个已采纳候选项。')
      return
    }
    execute('version', async () => {
      const response = await createDesignVersion(jobId, {
        selected_candidate_ids: selectedCandidateIds,
        actor: actor.trim(),
      })
      setDesign(response)
      setNotice(`已生成不可变设计草案 ${response.design_version.version_id}；原 GIS 成品保持不变。`)
    })
  }

  if (busy === 'loading') {
    return <BorderGlow as="section" className="design-workbench design-empty" data-scene-card role="status"><LoaderCircle className="spin" /><p>正在读取智能设计状态…</p></BorderGlow>
  }

  if (!design) {
    return <BorderGlow as="section" className="design-workbench design-empty" data-scene-card>
      <ScanSearch size={30} />
      <span className="page-kicker">POST-CONVERSION · USER CONTROLLED</span>
      <h2>存量资产复用与接入方案辅助设计</h2>
      <p>以转换后的资产网络为底座，查找待补接入与存疑走线。AI 解释现网复用方案，路径引擎校验承载和连接条件，工程人员审定后生成设计草案。源图未绘制入户线，只代表待设计机会，需要先确认工程范围。</p>
      {error && <p className="design-alert" role="alert"><AlertTriangle size={15} />{error}</p>}
      <button type="button" className="design-primary" onClick={startAnalysis} disabled={Boolean(busy)}>{busy === 'analyze' ? '正在分析…' : '开始设计待核项分析'}</button>
    </BorderGlow>
  }

  return <BorderGlow as="section" className="design-workbench" data-scene-card>
    <div className="design-head">
      <div><span className="page-kicker">存量资产复用 · 接入与走线草案</span><h2>基于迁移后的网络成果，辅助后续接入设计</h2><p>确认设计范围，选择接入对象，再比较复用路径。数据待补项先进入资料清单。</p></div>
      <span className={`design-spatial ${design.spatial_status === 'REAL_WORLD_CRS' ? 'ready' : ''}`}><CircleDot size={12} />{design.spatial_status}</span>
    </div>

    <ol className="design-stages" aria-label="智能设计阶段">
      {STAGES.map((stage, index) => <li className={index < completedStage ? 'done' : index === completedStage ? 'active' : ''} key={stage}><span>{index + 1}</span><b>{stage}</b></li>)}
    </ol>

    <div className="design-metrics">
      <div><small>设计待核项</small><b>{design.total_gaps}</b></div>
      <div><small>存疑线缆</small><b>{design.counts?.SUSPECT_CABLE || 0}</b></div>
      <div><small>待确认入户设计范围</small><b>{design.counts?.UNCONNECTED_PREMISE || 0}</b></div>
      <div><small>已生成方案</small><b>{design.scenario_count || 0}</b></div>
      <div><small>新设计版本</small><b>{design.version_count || 0}</b></div>
    </div>

    <div className="design-reviewer">
      <label><span>复核人</span><input value={actor} onChange={(event) => setActor(event.target.value)} /></label>
      <label><span>本次判定 / 候选审批依据</span><input value={reason} onChange={(event) => setReason(event.target.value)} /></label>
    </div>

    {error && <p className="design-alert" role="alert"><AlertTriangle size={15} />{error}</p>}
    {notice && <p className="design-notice" role="status"><Check size={15} />{notice}</p>}

      <div className="design-section-title"><div><small>LEVEL 1–2</small><h3>设计待核项与逐项确认</h3></div><button type="button" onClick={startAnalysis} disabled={Boolean(busy)}>重新扫描</button></div>
    <div className="design-filters" role="group" aria-label="缺口分类">
      {['ALL', ...Object.keys(GAP_LABELS)].map((kind) => <button type="button" aria-pressed={gapFilter === kind} className={gapFilter === kind ? 'active' : ''} key={kind} onClick={() => { setGapFilter(kind); setVisibleLimit(40) }}>{kind === 'ALL' ? `全部 ${gaps.length}` : `${GAP_LABELS[kind]} ${design.counts?.[kind] || 0}`}</button>)}
    </div>
    <div className="design-gap-list">
      {filteredGaps.slice(0, visibleLimit).map((gap) => {
        const decision = design.gap_decisions?.[gap.gap_id]
        return <div className="design-gap-row" key={gap.gap_id}>
          <input type="checkbox" aria-label={`选择 ${GAP_SUMMARIES[gap.kind] || gap.summary}`} checked={selectedSet.has(gap.gap_id)} onChange={() => toggleGap(gap.gap_id)} />
          <details className="design-gap">
          <summary>
            <span><b>{GAP_LABELS[gap.kind] || gap.kind}</b><small>{gap.layer || '跨图层'} · {gap.object_ids.join(', ')}</small></span>
            <em>{decision ? STATUS_LABELS[decision.status] : gap.severity}</em>
          </summary>
          <div className="design-gap-detail"><p>{GAP_SUMMARIES[gap.kind] || gap.summary}</p><dl><div><dt>规则</dt><dd>{gap.rule_id}</dd></div><div><dt>阻断输入</dt><dd>{gap.blocking_inputs.join(', ') || '无'}</dd></div></dl><code>{JSON.stringify(gap.evidence[0], null, 2)}</code>
            <div className="design-inline-actions">
              {gap.allowed_actions.includes('CONFIRMED_VALID') && <button type="button" disabled={Boolean(busy)} onClick={() => recordDecision(gap, 'CONFIRMED_VALID')}>确认现状有效</button>}
              {gap.allowed_actions.includes('EXCLUDED') && <button type="button" disabled={Boolean(busy)} onClick={() => recordDecision(gap, 'EXCLUDED')}>排除本项</button>}
              {gap.allowed_actions.includes('NEEDS_INFORMATION') && <button type="button" disabled={Boolean(busy)} onClick={() => recordDecision(gap, 'NEEDS_INFORMATION')}>标记待补资料</button>}
            </div>
          </div>
        </details></div>
      })}
      {!filteredGaps.length && <p className="design-zero">当前分类没有检测到设计待核项。</p>}
    </div>
    {visibleLimit < filteredGaps.length && <button type="button" className="design-more" onClick={() => setVisibleLimit((value) => value + 40)}>再显示 40 项</button>}

    <div className="design-generate">
      <button type="button" disabled={Boolean(busy) || !gaps.some((gap) => gap.kind === 'UNCONNECTED_PREMISE' && selectedSet.has(gap.gap_id))} onClick={() => generateScenario('UNCONNECTED_PREMISE', 'COMPLETION')}><Network size={17} /><span><b>确定性散户并网</b><small>AI 不可用时的规则方案，并明确标注非 AI</small></span></button>
      <button type="button" disabled={Boolean(busy) || !gaps.some((gap) => gap.kind === 'SUSPECT_CABLE' && selectedSet.has(gap.gap_id))} onClick={() => generateScenario('SUSPECT_CABLE', 'UPGRADE_OPTIMIZATION')}><GitFork size={17} /><span><b>确定性线路资格检查</b><small>只处理所选存疑项，不冒充 AI 优化</small></span></button>
    </div>

    <AiDesignPlanner
      jobId={jobId}
      design={design}
      selectedGapIds={selectedGapIds}
      actor={actor}
      reason={reason}
      onPlanned={handleAiPlanned}
    />

    <ExperimentalDesignPanel jobId={jobId} />

    {(activeScenario || design.scenario_count > 0) && <div className="design-candidates">
      <div className="design-section-title"><div><small>LEVEL 3–4</small><h3>设计候选审批与部分采纳</h3></div><span>{activeScenario ? `${candidates.length} CANDIDATES` : `${design.scenario_count} SAVED SCENARIOS`}</span></div>
      {design.scenarios?.length > 0 && <div className="design-scenario-tabs" role="group" aria-label="已生成方案">{design.scenarios.map((saved) => <button type="button" aria-pressed={activeScenario?.scenario_id === saved.scenario_id} key={saved.scenario_id} onClick={() => activateSavedScenario(saved)}><b>{saved.mode}</b><small>{saved.candidate_count} 项 · 修订 {saved.review_session?.revisions?.[saved.scenario_id] || 0}</small></button>)}</div>}
      {candidates.slice(0, visibleCandidateLimit).map((candidate) => {
        const blockers = blockingConstraintCount(candidate)
        const approved = candidate.design_status === 'APPROVED'
        const reviewable = ['CANDIDATE', 'REVIEWED', 'NEEDS_INFORMATION'].includes(candidate.design_status)
        const undoable = reviewSession?.undoable_decisions?.[activeScenario.scenario_id]
        const canUndo = undoable?.candidate_id === candidate.candidate_id
        return <article className="design-candidate" key={candidate.candidate_id}>
          <label><input type="checkbox" disabled={!approved} checked={selectedCandidates.has(candidate.candidate_id)} onChange={() => toggleCandidate(candidate.candidate_id)} /><span><b>{candidate.feature_type || candidate.relation_type || candidate.candidate_kind}</b><small>{candidate.candidate_id}</small></span></label>
          <p>{candidate.design_reason}</p>
          <div className="candidate-facts"><span>{STATUS_LABELS[candidate.design_status] || candidate.design_status}</span><span>{candidate.constraint_results?.length || 0} 条约束证据</span><span className={blockers ? 'blocked' : ''}>{blockers ? `${blockers} 条硬阻断` : '无硬阻断'}</span></div>
          <div className="design-inline-actions">
            {reviewable && <><button type="button" disabled={Boolean(busy) || Boolean(blockers)} onClick={() => previewCandidate(candidate, 'ACCEPT')}>{blockers ? '硬约束阻断，无法采纳' : '预览采纳'}</button><button type="button" disabled={Boolean(busy)} onClick={() => previewCandidate(candidate, 'REJECT')}>预览拒绝</button><button type="button" disabled={Boolean(busy)} onClick={() => previewCandidate(candidate, 'NEEDS_INFORMATION')}>预览待补资料</button><button type="button" disabled={Boolean(busy) || Boolean(blockers)} onClick={() => { setEditingCandidateId(candidate.candidate_id); setCandidateEdits((current) => ({ ...current, [candidate.candidate_id]: current[candidate.candidate_id] || JSON.stringify({ attributes: { NOTE: '请填写有证据支持的修改' } }, null, 2) })) }}>修改候选</button></>}
            {canUndo && <button type="button" disabled={Boolean(busy)} onClick={() => previewCandidate(candidate, 'UNDO')}>预览撤销上次决定</button>}
          </div>
          {editingCandidateId === candidate.candidate_id && <div className="design-edit"><label htmlFor={`edit-${candidate.candidate_id}`}>候选修改 JSON</label><textarea id={`edit-${candidate.candidate_id}`} value={candidateEdits[candidate.candidate_id] || ''} onChange={(event) => setCandidateEdits((current) => ({ ...current, [candidate.candidate_id]: event.target.value }))} /><div className="design-inline-actions"><button type="button" onClick={() => previewCandidate(candidate, 'MODIFY')}>预览修改</button><button type="button" onClick={() => setEditingCandidateId('')}>取消编辑</button></div></div>}
        </article>
      })}
      {visibleCandidateLimit < candidates.length && <button type="button" className="design-more" onClick={() => setVisibleCandidateLimit((value) => value + 40)}>再显示 40 个候选项</button>}
      {reviewPreview && <div className="design-confirm"><FileCheck2 size={20} /><p><b>等待最终确认</b><span>{reviewPreview.candidateId} · {REVIEW_ACTION_LABELS[reviewPreview.action]} · 当前修订 {reviewPreview.revision}</span></p><button type="button" disabled={Boolean(busy)} onClick={applyPreview}>确认写入候选审批日志</button><button type="button" onClick={() => setReviewPreview(null)}>取消</button></div>}
    </div>}

    <div className="design-version">
      <div><small>LEVEL 5 · IMMUTABLE DRAFT</small><h3>生成独立新版本</h3><p>只打包已审批且勾选的候选项；依赖项会按规则闭包纳入。原始转换成品不会被覆盖。</p></div>
      <button type="button" className="design-primary" disabled={Boolean(busy) || !selectedCandidateIds.length} onClick={createVersion}>生成部分采纳版本（{selectedCandidateIds.length}）</button>
    </div>
    {design.versions?.length > 0 && <div className="design-version-list">{design.versions.map((version) => <a key={version.version_id} href={fileUrl(jobId, `${version.path}/design_version_manifest.json`)} target="_blank" rel="noreferrer"><FileCheck2 size={16} /><span><b>{version.version_id}</b><small>{version.status} · {version.included_candidate_count} 项</small></span></a>)}</div>}
  </BorderGlow>
}

export default function DesignWorkbench({ jobId }) {
  return <DesignWorkbenchSession key={jobId} jobId={jobId} />
}

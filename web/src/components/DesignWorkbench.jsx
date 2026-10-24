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
  SUSPECT_CABLE: 'Cables to verify',
  UNCONNECTED_PREMISE: 'Access scope to confirm',
  UNRESOLVED_SERVICE_RELATION: 'Service relations to confirm',
  INPUT_EVIDENCE_GAP: 'Input evidence gaps',
}

const GAP_SUMMARIES = {
  SUSPECT_CABLE: 'Check the original cable route and connection evidence before designing changes.',
  UNCONNECTED_PREMISE: 'An access box is linked, but the source drawing has no explicit drop cable. Confirm whether the connection belongs in this design scope.',
}

const STATUS_LABELS = {
  PENDING: 'Pending decision',
  CONFIRMED_VALID: 'Confirmed valid',
  EXCLUDED: 'Excluded',
  NEEDS_INFORMATION: 'Needs information',
  CANDIDATE: 'Candidate',
  REVIEWED: 'Reviewed',
  APPROVED: 'Approved',
  REJECTED: 'Rejected',
  PUBLISHED: 'Published',
}

const STAGES = ['Find reuse opportunities', 'Confirm scope', 'Agent planning', 'Generate candidates', 'Review candidates', 'Create version']
const REVIEW_ACTION_LABELS = {
  ACCEPT: 'Accept',
  REJECT: 'Reject',
  NEEDS_INFORMATION: 'Needs information',
  MODIFY: 'Modify',
  UNDO: 'Undo',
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
          setNotice('Candidate review changed elsewhere. The latest revision is loaded; preview your decision again.')
          return
        } catch (refreshError) {
          setError(refreshError.message || requestError.message)
          return
        }
      }
      setError(requestError.message || 'The operation failed. Check the input and try again.')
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
      setNotice(`Found ${summary.total_gaps} design items to verify. Source GIS delivery is unchanged.`)
    })
  }

  function recordDecision(gap, status) {
    if (!actor.trim() || !reason.trim()) {
      setError('Enter the reviewer and decision evidence first.')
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
      setNotice(`${GAP_LABELS[gap.kind] || gap.kind} recorded as "${STATUS_LABELS[status]}".`)
    })
  }

  function generateScenario(kind, mode) {
    const gapIds = gaps
      .filter((gap) => gap.kind === kind && selectedSet.has(gap.gap_id))
      .map((gap) => gap.gap_id)
    if (!gapIds.length) {
      setError(`Select at least one item in "${GAP_LABELS[kind]}".`)
      return
    }
    execute(`scenario:${kind}`, async () => {
      const response = await generateDesignScenario(jobId, {
        mode,
        selected_gap_ids: gapIds,
      })
      restoreSummary(response, response.generated_scenario.scenario_id)
      setNotice(`Generated ${response.generated_scenario.candidate_objects.length + response.generated_scenario.candidate_relations.length} candidates. Delivery data has not been changed.`)
    })
  }

  async function handleAiPlanned(aiRun) {
    const refreshed = await getDesign(jobId)
    restoreSummary(refreshed, aiRun.scenario_ids?.[0])
  }

  function previewCandidate(candidate, action) {
    if (!actor.trim() || !reason.trim()) {
      setError('Enter the reviewer and evidence for candidate approval.')
      return
    }
    let proposedChanges
    if (action === 'MODIFY') {
      try {
        proposedChanges = JSON.parse(candidateEdits[candidate.candidate_id] || '')
      } catch {
        setError('Candidate edits must be a valid JSON object.')
        return
      }
      if (!proposedChanges || Array.isArray(proposedChanges) || typeof proposedChanges !== 'object' || !Object.keys(proposedChanges).length) {
        setError('Candidate edits must be a non-empty JSON object.')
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
      setNotice('The preview passed constraint checks. Confirm to save the candidate decision.')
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
      setNotice('The decision is saved in the version-locked log. Continue reviewing or create a version from approved candidates.')
    })
  }

  function createVersion() {
    if (!selectedCandidateIds.length) {
      setError('Select at least one approved candidate.')
      return
    }
    execute('version', async () => {
      const response = await createDesignVersion(jobId, {
        selected_candidate_ids: selectedCandidateIds,
        actor: actor.trim(),
      })
      setDesign(response)
      setNotice(`Created immutable design draft ${response.design_version.version_id}. Original GIS delivery is unchanged.`)
    })
  }

  if (busy === 'loading') {
    return <BorderGlow as="section" className="design-workbench design-empty" data-scene-card role="status"><LoaderCircle className="spin" /><p>Loading design status…</p></BorderGlow>
  }

  if (!design) {
    return <BorderGlow as="section" className="design-workbench design-empty" data-scene-card>
      <ScanSearch size={30} />
      <span className="page-kicker">POST-CONVERSION / USER CONTROLLED</span>
      <h2>Plan access using existing assets</h2>
      <p>Find missing access connections and routes to verify in the converted network. The agent proposes reuse options, the route engine checks paths and connections, and reviewers approve draft designs. Confirm the scope before designing drop cables absent from the source.</p>
      {error && <p className="design-alert" role="alert"><AlertTriangle size={15} />{error}</p>}
      <button type="button" className="design-primary" onClick={startAnalysis} disabled={Boolean(busy)}>{busy === 'analyze' ? 'Analyzing…' : 'Find design items to review'}</button>
    </BorderGlow>
  }

  return <BorderGlow as="section" className="design-workbench" data-scene-card>
    <div className="design-head">
      <div><span className="page-kicker">ASSET REUSE / ACCESS AND ROUTE DRAFTS</span><h2>Plan the next connections from your network</h2><p>Confirm the scope, select access targets and compare reuse paths. Missing inputs are listed before planning.</p></div>
      <span className={`design-spatial ${design.spatial_status === 'REAL_WORLD_CRS' ? 'ready' : ''}`}><CircleDot size={12} />{design.spatial_status}</span>
    </div>

    <ol className="design-stages" aria-label="Design workflow">
      {STAGES.map((stage, index) => <li className={index < completedStage ? 'done' : index === completedStage ? 'active' : ''} key={stage}><span>{index + 1}</span><b>{stage}</b></li>)}
    </ol>

    <div className="design-metrics">
      <div><small>Design items to review</small><b>{design.total_gaps}</b></div>
      <div><small>Cables to verify</small><b>{design.counts?.SUSPECT_CABLE || 0}</b></div>
      <div><small>Drop-cable scope to confirm</small><b>{design.counts?.UNCONNECTED_PREMISE || 0}</b></div>
      <div><small>Saved scenarios</small><b>{design.scenario_count || 0}</b></div>
      <div><small>New design versions</small><b>{design.version_count || 0}</b></div>
    </div>

    <div className="design-reviewer">
      <label><span>Reviewer</span><input value={actor} onChange={(event) => setActor(event.target.value)} /></label>
      <label><span>Decision or approval evidence</span><input value={reason} onChange={(event) => setReason(event.target.value)} /></label>
    </div>

    {error && <p className="design-alert" role="alert"><AlertTriangle size={15} />{error}</p>}
    {notice && <p className="design-notice" role="status"><Check size={15} />{notice}</p>}

      <div className="design-section-title"><div><small>LEVEL 1–2</small><h3>Review design items and confirm scope</h3></div><button type="button" onClick={startAnalysis} disabled={Boolean(busy)}>Scan again</button></div>
    <div className="design-filters" role="group" aria-label="Design item categories">
      {['ALL', ...Object.keys(GAP_LABELS)].map((kind) => <button type="button" aria-pressed={gapFilter === kind} className={gapFilter === kind ? 'active' : ''} key={kind} onClick={() => { setGapFilter(kind); setVisibleLimit(40) }}>{kind === 'ALL' ? `All ${gaps.length}` : `${GAP_LABELS[kind]} ${design.counts?.[kind] || 0}`}</button>)}
    </div>
    <div className="design-gap-list">
      {filteredGaps.slice(0, visibleLimit).map((gap) => {
        const decision = design.gap_decisions?.[gap.gap_id]
        return <div className="design-gap-row" key={gap.gap_id}>
          <input type="checkbox" aria-label={`Select ${GAP_SUMMARIES[gap.kind] || gap.summary}`} checked={selectedSet.has(gap.gap_id)} onChange={() => toggleGap(gap.gap_id)} />
          <details className="design-gap">
          <summary>
            <span><b>{GAP_LABELS[gap.kind] || gap.kind}</b><small>{gap.layer || 'Across layers'} / {gap.object_ids.join(', ')}</small></span>
            <em>{decision ? STATUS_LABELS[decision.status] : gap.severity}</em>
          </summary>
          <div className="design-gap-detail"><p>{GAP_SUMMARIES[gap.kind] || gap.summary}</p><dl><div><dt>Rule</dt><dd>{gap.rule_id}</dd></div><div><dt>Blocking inputs</dt><dd>{gap.blocking_inputs.join(', ') || 'None'}</dd></div></dl><code>{JSON.stringify(gap.evidence[0], null, 2)}</code>
            <div className="design-inline-actions">
              {gap.allowed_actions.includes('CONFIRMED_VALID') && <button type="button" disabled={Boolean(busy)} onClick={() => recordDecision(gap, 'CONFIRMED_VALID')}>Confirm current condition</button>}
              {gap.allowed_actions.includes('EXCLUDED') && <button type="button" disabled={Boolean(busy)} onClick={() => recordDecision(gap, 'EXCLUDED')}>Exclude item</button>}
              {gap.allowed_actions.includes('NEEDS_INFORMATION') && <button type="button" disabled={Boolean(busy)} onClick={() => recordDecision(gap, 'NEEDS_INFORMATION')}>Request information</button>}
            </div>
          </div>
        </details></div>
      })}
      {!filteredGaps.length && <p className="design-zero">No design items were found in this category.</p>}
    </div>
    {visibleLimit < filteredGaps.length && <button type="button" className="design-more" onClick={() => setVisibleLimit((value) => value + 40)}>Show 40 more</button>}

    <div className="design-generate">
      <button type="button" disabled={Boolean(busy) || !gaps.some((gap) => gap.kind === 'UNCONNECTED_PREMISE' && selectedSet.has(gap.gap_id))} onClick={() => generateScenario('UNCONNECTED_PREMISE', 'COMPLETION')}><Network size={17} /><span><b>Rule-based access planning</b><small>A deterministic alternative when the agent is unavailable</small></span></button>
      <button type="button" disabled={Boolean(busy) || !gaps.some((gap) => gap.kind === 'SUSPECT_CABLE' && selectedSet.has(gap.gap_id))} onClick={() => generateScenario('SUSPECT_CABLE', 'UPGRADE_OPTIMIZATION')}><GitFork size={17} /><span><b>Rule-based route eligibility</b><small>Check only the selected routes with deterministic rules</small></span></button>
    </div>

    <AiDesignPlanner
      jobId={jobId}
      design={design}
      selectedGapIds={selectedGapIds}
      actor={actor}
      reason={reason}
      onPlanned={handleAiPlanned}
    />

    {(activeScenario || design.scenario_count > 0) && <div className="design-candidates">
      <div className="design-section-title"><div><small>LEVEL 3–4</small><h3>Review candidates and select what to adopt</h3></div><span>{activeScenario ? `${candidates.length} CANDIDATES` : `${design.scenario_count} SAVED SCENARIOS`}</span></div>
      {design.scenarios?.length > 0 && <div className="design-scenario-tabs" role="group" aria-label="Saved scenarios">{design.scenarios.map((saved) => <button type="button" aria-pressed={activeScenario?.scenario_id === saved.scenario_id} key={saved.scenario_id} onClick={() => activateSavedScenario(saved)}><b>{saved.mode}</b><small>{saved.candidate_count} items / Revision {saved.review_session?.revisions?.[saved.scenario_id] || 0}</small></button>)}</div>}
      {candidates.slice(0, visibleCandidateLimit).map((candidate) => {
        const blockers = blockingConstraintCount(candidate)
        const approved = candidate.design_status === 'APPROVED'
        const reviewable = ['CANDIDATE', 'REVIEWED', 'NEEDS_INFORMATION'].includes(candidate.design_status)
        const undoable = reviewSession?.undoable_decisions?.[activeScenario.scenario_id]
        const canUndo = undoable?.candidate_id === candidate.candidate_id
        return <article className="design-candidate" key={candidate.candidate_id}>
          <label><input type="checkbox" disabled={!approved} checked={selectedCandidates.has(candidate.candidate_id)} onChange={() => toggleCandidate(candidate.candidate_id)} /><span><b>{candidate.feature_type || candidate.relation_type || candidate.candidate_kind}</b><small>{candidate.candidate_id}</small></span></label>
          <p>{candidate.design_reason}</p>
          <div className="candidate-facts"><span>{STATUS_LABELS[candidate.design_status] || candidate.design_status}</span><span>{candidate.constraint_results?.length || 0} constraint records</span><span className={blockers ? 'blocked' : ''}>{blockers ? `${blockers} hard blockers` : 'No hard blockers'}</span></div>
          <div className="design-inline-actions">
            {reviewable && <><button type="button" disabled={Boolean(busy) || Boolean(blockers)} onClick={() => previewCandidate(candidate, 'ACCEPT')}>{blockers ? 'Blocked by constraints' : 'Preview acceptance'}</button><button type="button" disabled={Boolean(busy)} onClick={() => previewCandidate(candidate, 'REJECT')}>Preview rejection</button><button type="button" disabled={Boolean(busy)} onClick={() => previewCandidate(candidate, 'NEEDS_INFORMATION')}>Preview information request</button><button type="button" disabled={Boolean(busy) || Boolean(blockers)} onClick={() => { setEditingCandidateId(candidate.candidate_id); setCandidateEdits((current) => ({ ...current, [candidate.candidate_id]: current[candidate.candidate_id] || JSON.stringify({ attributes: { NOTE: 'Enter an evidence-backed change' } }, null, 2) })) }}>Edit candidate</button></>}
            {canUndo && <button type="button" disabled={Boolean(busy)} onClick={() => previewCandidate(candidate, 'UNDO')}>Preview undo</button>}
          </div>
          {editingCandidateId === candidate.candidate_id && <div className="design-edit"><label htmlFor={`edit-${candidate.candidate_id}`}>Candidate changes as JSON</label><textarea id={`edit-${candidate.candidate_id}`} value={candidateEdits[candidate.candidate_id] || ''} onChange={(event) => setCandidateEdits((current) => ({ ...current, [candidate.candidate_id]: event.target.value }))} /><div className="design-inline-actions"><button type="button" onClick={() => previewCandidate(candidate, 'MODIFY')}>Preview changes</button><button type="button" onClick={() => setEditingCandidateId('')}>Cancel editing</button></div></div>}
        </article>
      })}
      {visibleCandidateLimit < candidates.length && <button type="button" className="design-more" onClick={() => setVisibleCandidateLimit((value) => value + 40)}>Show 40 more candidates</button>}
      {reviewPreview && <div className="design-confirm"><FileCheck2 size={20} /><p><b>Ready for confirmation</b><span>{reviewPreview.candidateId} / {REVIEW_ACTION_LABELS[reviewPreview.action]} / Current revision {reviewPreview.revision}</span></p><button type="button" disabled={Boolean(busy)} onClick={applyPreview}>Confirm and save decision</button><button type="button" onClick={() => setReviewPreview(null)}>Cancel</button></div>}
    </div>}

    <div className="design-version">
      <div><small>LEVEL 5 / IMMUTABLE DRAFT</small><h3>Create an independent version</h3><p>Package only selected approved candidates, including required dependencies. The original conversion is retained.</p></div>
      <button type="button" className="design-primary" disabled={Boolean(busy) || !selectedCandidateIds.length} onClick={createVersion}>Create version from {selectedCandidateIds.length} selected candidates</button>
    </div>
    {design.versions?.length > 0 && <div className="design-version-list">{design.versions.map((version) => <a key={version.version_id} href={fileUrl(jobId, `${version.path}/design_version_manifest.json`)} target="_blank" rel="noreferrer"><FileCheck2 size={16} /><span><b>{version.version_id}</b><small>{version.status} / {version.included_candidate_count} items</small></span></a>)}</div>}
  </BorderGlow>
}

export default function DesignWorkbench({ jobId }) {
  return <DesignWorkbenchSession key={jobId} jobId={jobId} />
}

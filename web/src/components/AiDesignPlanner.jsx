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
  CAPACITY_PORT_EVIDENCE: 'Provide current port occupancy and remaining-port records for the access box. Nominal capacity alone does not establish available ports.',
  PREMISE_CONNECTION_MODE: 'Verify the connection method and local infrastructure type for this premise.',
  SERVICE_ROOT_REACHABILITY: 'Verify the optical connection from the access box to its upstream service root.',
  CONFLICTING_CARRIER_EVIDENCE: 'Carrier attributes conflict. Check the source CAD infrastructure type, subtype and pole-route links.',
  SUPPORTED_CARRIER_PATH: 'Provide a traceable carrier path with pole or duct routes and endpoint connections before generating another plan.',
  BOITE_SUPPORT_RELATION: 'Verify CODE_PTC against the actual pole or chamber supporting the access box.',
  CONFIRMED_OUTPUT_CRS: 'Confirm the coordinate system before calculating engineering distances.',
  NO_EXECUTABLE_CANDIDATE: 'Complete the evidence for the selected access targets before generating an executable candidate.',
}
const ROUTE_POLICIES = [
  ['REUSE_FIRST', 'Reuse existing network first'],
  ['MIN_NEW_BUILD', 'Minimize new construction'],
  ['SHORTEST_VALID', 'Shortest valid route'],
  ['BALANCED', 'Balanced'],
]

function shortDigest(value) {
  return value ? `${value.slice(0, 12)}…${value.slice(-6)}` : 'Not recorded'
}

function refList(values) {
  return values?.length ? values.join(' / ') : 'None'
}

function AlternativeCard({ intent }) {
  return <article className="ai-alternative">
    <header><span>Option {intent.alternative_rank}</span><em>{intent.task_kind}</em></header>
    <h4>{ROUTE_POLICIES.find(([value]) => value === intent.route_policy)?.[1] || intent.route_policy}</h4>
    <p>{intent.rationale}</p>
    <dl>
      <div><dt>Target objects</dt><dd>{refList(intent.target_refs)}</dd></div>
      <div><dt>Access anchors</dt><dd>{refList(intent.anchor_refs)}</dd></div>
      <div><dt>Via objects</dt><dd>{refList(intent.via_refs)}</dd></div>
      <div><dt>Applicable references</dt><dd>{intent.standard_refs?.length ? refList(intent.standard_refs) : 'Based on project data and constraints; safety compliance has not been assessed'}</dd></div>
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
  const model = 'server'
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
      setError('Select at least one engineering gap above.')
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
        ? `The online agent generated ${result.scenario_ids.length} reviewable scenarios.`
        : 'The model was called, but hard constraints blocked the plan from release.')
    } catch (requestError) {
      setError(requestError.message || 'Unable to generate design scenarios.')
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
      setError('Replanning requires at least one anchor from the evidence packet.')
      return
    }
    const viaRefs = viaText.split(',').map((item) => item.trim()).filter(Boolean)
    const unknown = [...anchorRefs, ...viaRefs].filter((ref) => !factRefs.includes(ref))
    if (unknown.length) {
      setError(`References missing from the evidence packet: ${unknown.join(', ')}`)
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
      setNotice('Your constraints have been logged separately and the online agent has replanned.')
    } catch (requestError) {
      setError(requestError.message || 'Agent replanning failed.')
    } finally {
      setBusy('')
    }
  }

  return <section className="ai-planner" aria-labelledby="ai-planner-title">
    <div className="ai-planner-head">
      <div><small>DESIGN WITH ENGINEERING EVIDENCE</small><h3 id="ai-planner-title"><Sparkles size={19} />Agent-assisted design</h3><p>The agent proposes design intentions. The deterministic engine validates object references, geometry and engineering constraints.</p></div>
      <p className="agent-design-service">The server connects to the online agent. No model installation is needed; results identify the model actually used.</p>
    </div>
    <div className="ai-plan-action">
      <p><b>{selectedGapIds.length}</b><span>selected gaps in the evidence packet</span></p>
      <button type="button" onClick={plan} disabled={Boolean(busy) || !selectedGapIds.length}>{busy === 'plan' ? <><LoaderCircle className="spin" size={15} />Agent planning…</> : <><Bot size={15} />Generate and compare options</>}</button>
    </div>
    {error ? <p className="ai-error" role="alert"><AlertTriangle size={14} />{error}<a href="/#intake">Check service status</a></p> : null}
    {notice ? <p className="ai-notice" role="status"><CheckCircle2 size={14} />{notice}</p> : null}

    {run ? <>
      <div className="ai-run-facts">
        <span className={run.actual_model_inference ? 'actual' : 'not-used'}>{run.actual_model_inference ? `${run.model_responses?.telemetry?.at(-1)?.ollama?.model || run.model} called` : 'Model not called'}</span>
        <span>{run.status}</span><span>Run {run.run_id}</span><span>Service identifier {shortDigest(run.model_digest)}</span><span>Knowledge index {shortDigest(run.knowledge_index_digest)}</span>
      </div>
      <div className="ai-evidence-summary">
        <div><small>Evidence objects</small><b>{facts.length}</b></div><div><small>Reference excerpts</small><b>{standards.length}</b></div><div><small>Model options</small><b>{intents.length}</b></div><div><small>Agent revision rounds</small><b>{run.revision_count || 0}</b></div><div className={hardFailureCount ? 'blocked' : ''}><small>Hard blockers</small><b>{hardFailureCount}</b></div>
      </div>

      <div className="ai-section-title"><GitCompareArrows size={17} /><div><small>ALTERNATIVES</small><h4>Compare design options</h4></div></div>
      <div className="ai-alternatives">{intents.map((intent) => <AlternativeCard intent={intent} key={intent.intent_id} />)}</div>

      {standards.length > 0 && <details className="ai-standards"><summary>Source excerpts and pages / {standards.length} (verify applicability)</summary><div>{standards.slice(0, 8).map((chunk) => <article key={chunk.chunk_id}><header><b>{chunk.document_title}</b><span>Page {chunk.page_start}{chunk.page_end !== chunk.page_start ? `–${chunk.page_end}` : ''}</span></header><p>{chunk.text}</p></article>)}</div></details>}

        {rounds.length ? <details className="ai-rounds"><summary>Model revisions and constraint feedback / {rounds.length} rounds</summary><pre>{JSON.stringify(rounds, null, 2)}</pre></details> : null}
        {run.status === 'BLOCKED' && <div className="ai-rounds" role="status"><h4>Evidence needed before continuing</h4><ul>{[...new Set(rounds.flatMap(round => (round.hard_failures || []).map(item => item.code)))].map(code => <li key={code}>{BLOCKER_HELP[code] || `Check the source evidence required for ${code}; see the constraint feedback.`}</li>)}</ul><p>Automatic retries stopped because evidence is missing. Add the evidence before generating another plan. This run did not change formal assets.</p></div>}

      <div className="ai-adjustment">
        <div><Route size={18} /><span><b>Revise constraints using source evidence</b><small>Choose objects already in the server evidence packet. New coordinates, capacities and asset codes are not accepted here.</small></span></div>
        <label><span>Access anchors</span><div className="ai-ref-options">{factRefs.map((ref) => <button type="button" aria-pressed={anchorRefs.includes(ref)} onClick={() => toggleAnchor(ref)} key={ref}>{ref}</button>)}</div></label>
        <label><span>Via objects (comma-separated)</span><input value={viaText} onChange={(event) => setViaText(event.target.value)} placeholder="Use references from the evidence above" /></label>
        <label><span>Route policy</span><select value={routePolicy} onChange={(event) => setRoutePolicy(event.target.value)}>{ROUTE_POLICIES.map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label>
        <button type="button" onClick={revise} disabled={Boolean(busy) || !run.actual_model_inference}>{busy === 'revise' ? <><LoaderCircle className="spin" size={14} />Recalculating…</> : <><RefreshCw size={14} />Replan with your constraints</>}</button>
      </div>

      <button className="ai-handoff" type="button" disabled={run.status !== 'COMPLETED' || !run.scenario_ids?.length} onClick={() => onPlanned(run)}>{run.status === 'COMPLETED' ? 'Continue to candidate review below' : 'Resolve hard constraints before release'}</button>
    </> : null}
  </section>
}

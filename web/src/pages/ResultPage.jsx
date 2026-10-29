import { useEffect, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import {
  AlertTriangle,
  ArrowDownToLine,
  ArrowRight,
  CheckCircle2,
  Database,
  FileArchive,
  FileJson2,
  FileText,
  Gauge,
  GitBranch,
  Layers3,
  Network,
  Plus,
  ScanSearch,
  ShieldCheck,
} from 'lucide-react'
import { AppHeader } from '../App'
import PageNext from '../components/PageNext'
import BorderGlow from '../components/BorderGlow'
import SceneHeading from '../components/SceneHeading'
import usePageMotion from '../components/usePageMotion'
import { SlideDeck, Slide } from '../components/SlideDeck'
import DeliveryEvidence from '../components/DeliveryEvidence'
import DesignWorkbench from '../components/DesignWorkbench'
import ReviewWorkbench from '../components/ReviewWorkbench'
import { buildTopology, fileUrl, getJob, getTopologyStatus, API_ROOT, evaluateLabels } from '../api'
import { canOpenTopology, topologyStatusPresentation } from '../topologyProject'

const layerOrder = ['SITE', 'BOITE', 'PTECH', 'IMB', 'CABLE', 'INFRASTRUCTURE', 'ZPM', 'ZNRO']

function resultSlideIds(hasSpatialReview) {
  return ['result-overview', 'delivery-evidence', ...(hasSpatialReview ? ['spatial-review'] : []), 'network-anatomy', 'smart-review', 'assisted-design', 'deliverables']
}

function fileIcon(name) {
  if (/\.json$|\.geojson$/i.test(name)) return <FileJson2 size={16} />
  if (/\.html$|\.md$/i.test(name)) return <FileText size={16} />
  if (/\.gpkg$|\.shp$/i.test(name)) return <Database size={16} />
  return <FileArchive size={16} />
}

function ResultPage() {
  const { jobId } = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const [job, setJob] = useState(location.state?.job || null)
  usePageMotion('.result-page', job?.status === 'completed')
  const [error, setError] = useState('')
  const [evaluation, setEvaluation] = useState(null)
  const [spatialState, setSpatialState] = useState(null)
  const [manifestState, setManifestState] = useState({ key: '', data: null, error: '' })
  const [topologyState, setTopologyState] = useState({ status: undefined, error: '', building: false })

  const manifestFile = job?.result?.conversion_manifest || job?.result?.output_files?.find(name => name === 'conversion_manifest.json')
  const manifestKey = `${jobId}/${manifestFile || ''}`
  const manifest = manifestState.key === manifestKey ? manifestState.data : null
  const manifestError = manifestState.key === manifestKey ? manifestState.error : ''
  useEffect(() => {
    if (!manifestFile) return
    const controller = new AbortController()
    fetch(fileUrl(jobId, manifestFile), { signal: controller.signal }).then(async response => {
      if (!response.ok) throw new Error('The delivery manifest could not be loaded. Download it from the deliverables to inspect it.')
      return response.json()
    }).then(async data => {
      if (data.workflow?.path && !Array.isArray(data.workflow.stages)) {
        const response = await fetch(fileUrl(jobId, data.workflow.path), { signal: controller.signal })
        if (!response.ok) throw new Error('The workflow could not be loaded. Open the portable workflow from deliverables.')
        const workflow = await response.json()
        if (workflow.source_sha256?.toLowerCase() !== data.source?.sha256?.toLowerCase()) throw new Error('The workflow belongs to a different source. Review source binding.')
        data = { ...data, workflow }
      }
      setManifestState({ key: manifestKey, data, error: '' })
    }).catch(error => { if (error.name !== 'AbortError') setManifestState({ key: manifestKey, data: null, error: error.message }) })
    return () => controller.abort()
  }, [jobId, manifestFile, manifestKey])

  useEffect(() => {
    let cancelled = false
    getJob(jobId).then((snapshot) => {
      if (cancelled) return
      if (snapshot.status !== 'completed') {
        navigate(`/process/${jobId}`, { replace: true, state: { initialJob: snapshot } })
        return
      }
      setJob(snapshot)
    }).catch((requestError) => !cancelled && setError(requestError.message))
    return () => { cancelled = true }
  }, [jobId, navigate])

  useEffect(() => {
    const controller = new AbortController()
    getTopologyStatus(jobId, { signal: controller.signal })
      .then((data) => setTopologyState({ status: data.status, error: '', building: false }))
      .catch((requestError) => {
        if (requestError.name !== 'AbortError') setTopologyState({ status: undefined, error: requestError.message, building: false })
      })
    return () => controller.abort()
  }, [jobId])

  useEffect(() => {
    async function refresh() {
      try { const response = await fetch(`${API_ROOT}/jobs/${encodeURIComponent(jobId)}/spatial-review`); if(response.ok) setSpatialState(await response.json()) } catch { /* Optional review state is retried after save. */ }
    }
    function saved(event) { if(event.origin === window.location.origin && event.data?.type === 'fiberweave-spatial-review-saved') refresh() }
    if(job?.status === 'completed') refresh()
    window.addEventListener('message', saved)
    return () => window.removeEventListener('message', saved)
  }, [jobId, job?.status])

  const result = job?.result || {}
  const audit = result.audit || {}
  const counters = audit.counters || {}
  const health = audit.health || result.health || {}
  const directLayerCounts = manifest?.layer_counts || audit.layer_distribution || {}
  const layerCounts = Object.fromEntries(
    layerOrder.map((layer) => [layer, directLayerCounts[layer] ?? counters[`layer_${layer}`] ?? null]),
  )
  const maxLayer = Math.max(1, ...Object.values(layerCounts))
  const businessFeatures = manifest?.layer_counts
    ? layerOrder.reduce((count, layer) => count + (manifest.layer_counts[layer] || 0), 0)
    : counters.business_features ?? result.total_gis_features ?? counters.output_features
  const unresolved = manifest?.unresolved || {}
  const crs = manifest?.crs || audit.crs || {}
  const outputFiles = (result.output_files || []).filter((name) => !/^input\.(dwg|dxf)$/i.test(name))
  const reportFile = outputFiles.find((name) => /_report\.html$/i.test(name))
  const score = health.available === false ? null : health.structural_score ?? health.score
  const mappingRate = result.stats?.effective_auto_rate ?? result.stats?.auto_conversion_rate
  const acceptance = result.stats?.automatic_acceptance_breakdown
  const modelAudit = result.stats?.llm_context
  const ruleShare = acceptance?.rule_direct_share ?? mappingRate
  const slideIds = resultSlideIds(outputFiles.includes('audit/review.html'))
  const topologyView = topologyStatusPresentation(topologyState.building ? 'BUILDING' : topologyState.status)
  const deliveryReviewUrl = `${API_ROOT}/delivery-review/job/${encodeURIComponent(jobId)}/ui`

  const requestTopologyBuild = async () => {
    setTopologyState((current) => ({ ...current, building: true, error: '' }))
    try {
      await buildTopology(jobId)
      const refreshed = await getTopologyStatus(jobId)
      setTopologyState({ status: refreshed.status, error: '', building: false })
    } catch (requestError) {
      setTopologyState({ status: 'FAILED', error: requestError.message, building: false })
    }
  }

  if (error) {
    return (
      <SlideDeck className="result-page" ids={slideIds}><AppHeader current={3} minimal /><div className="result-error"><AlertTriangle size={28} /><h1>Unable to load results</h1><p>{error}</p><Link to="/">Back to workspace</Link></div></SlideDeck>
    )
  }

  if (job?.status !== 'completed') return <SlideDeck className="result-page" ids={slideIds}><AppHeader current={3} minimal /><div className="result-error" role="status"><h1>Loading results…</h1><p>Waiting for the server to confirm completion.</p></div></SlideDeck>

  return (
    <SlideDeck className="result-page" ids={slideIds}>
      <AppHeader current={3} minimal />
      <div className="result-shell">
        <Slide id="result-overview" data-page-screen data-first-screen>
        <div className="result-hero">
          <div>
            <span className="page-kicker">EVIDENCE & DELIVERY</span>
            <h1 className="hero-title"><span className="title-mask"><span className="title-line">Conversion complete.</span></span><span className="title-mask"><em className="title-line">Evidence retained.</em></span></h1>
            <p data-hero-reveal>Asset data, source references and audit records are included. These are actual run statistics; automatic acceptance is recorded separately from measured accuracy.</p>
          </div>
          <div className="completion-seal"><CheckCircle2 size={30} /><span>PIPELINE</span><b>COMPLETE</b><small>{jobId?.slice(-8)}</small></div>
        </div>

        <div className="result-metrics">
          <BorderGlow as="article" data-hero-reveal><Layers3 size={17} /><span>Asset features</span><b>{businessFeatures ?? '—'}</b><small>FORMAL FEATURES</small></BorderGlow>
          <BorderGlow as="article" data-hero-reveal><GitBranch size={17} /><span>Network edges / nodes</span><b>{result.total_network_edges ?? '—'}<i>/</i>{result.total_network_nodes ?? '—'}</b><small>EDGES / NODES</small></BorderGlow>
          <BorderGlow as="article" data-hero-reveal><Gauge size={17} /><span>Structural health</span><b>{Number.isFinite(score) ? `${(score * 100).toFixed(1)}%` : '—'}</b><small>STRUCTURAL CHECK</small></BorderGlow>
          <BorderGlow as="article" data-hero-reveal><ScanSearch size={17} /><span>Direct source-rule share</span><b>{Number.isFinite(ruleShare) ? `${(ruleShare * 100).toFixed(1)}%` : '—'}</b><small>DIRECT SOURCE / DELIVERY</small></BorderGlow>
        </div>
        <BorderGlow as="section" className="model-audit-card" data-hero-reveal>
          <div><span className="page-kicker">{modelAudit?.provider === 'api' ? 'API INTELLIGENCE' : 'LOCAL INTELLIGENCE'}</span><h2>Trace the model contribution.</h2>
            <p>Direct source-rule share uses delivered asset features as its denominator. Derived objects are audited separately; model verification and human validation are distinct.</p></div>
          {acceptance && <dl><div><dt>Accepted by source rules</dt><dd>{acceptance.source_rule_accepted}</dd></div><div><dt>Accepted after model evidence checks</dt><dd>{acceptance.source_model_verified}</dd></div><div><dt>Derived objects / Separate audit</dt><dd>{acceptance.derived_without_direct_semantic}</dd></div><div><dt>Total asset features</dt><dd>{acceptance.denominator}</dd></div></dl>}
          {modelAudit?.enabled && <p>Skipped {modelAudit.skipped_resolved_objects ?? '—'} resolved derived objects. Locate suggestions in Map and source evidence. Accuracy gains and time savings have not been measured.</p>}
          {modelAudit?.enabled && <p>{modelAudit.cache_note || 'Cached results are reused only for identical evidence and model versions. An empty initial cache does not measure model contribution.'}</p>}
          {modelAudit?.status === 'no_actionable_candidates' && <p>No candidates needed model analysis; no requests were sent.</p>}
          {modelAudit?.enabled ? <p role="status">{modelAudit.model} / Suggestions: {modelAudit.suggestion_groups ?? "—"} groups / Objects: {modelAudit.candidate_objects ?? 0} / Requests: {modelAudit.api_requests ?? 0} ({modelAudit.successful_requests ?? "—"} successful) / Cache hits: {modelAudit.cache_hits ?? 0} / {modelAudit.wall_seconds ?? '—'} s{modelAudit.skipped_budget ? ` / ${modelAudit.skipped_budget} objects exceeded the run budget` : ''}{modelAudit.failures ? ` / Failed calls: ${modelAudit.failures} / ${modelAudit.last_error}` : ''}</p> : modelAudit?.status === 'rules_fallback' ? <p role="status">Model {modelAudit.model} was unavailable. The conversion completed using existing rules. {modelAudit.provider === 'api' ? 'Check the API endpoint, credentials and model access before retrying.' : 'Check the model service before enabling it for another run.'}</p> : <p>The model was not enabled for this run. When enabled, it reviews unresolved semantics and explicit review candidates. Suggestions require source-attribute and geometry checks before acceptance.</p>}
        </BorderGlow>

        <PageNext target="delivery-evidence" label="Capabilities and evidence" />
        </Slide>
        <DeliveryEvidence result={result} manifest={manifest} error={manifestError} artifactUrl={name => fileUrl(jobId, name)} nextTarget={outputFiles.includes('audit/review.html') ? 'spatial-review' : 'network-anatomy'} />
        {outputFiles.includes('audit/review.html') && <Slide id="spatial-review" data-page-screen data-motion-scene><SceneHeading>Map and source evidence</SceneHeading><BorderGlow as="section" className="downloads-card review-map-card" data-scene-card>
          <h2>Review locations and source evidence</h2>
          {manifest?.workflow?.artifacts?.review_binding && <p><a href={deliveryReviewUrl} target="_blank" rel="noreferrer">Open full source and registration workspace</a> — inspect linked source instances, save control points, preview residuals and create a separate QGIS delivery version.</p>}
          {spatialState && <p role="status">{spatialState.duplicate_spatial_review_exempt ? "This spatial evidence has already been reviewed." : `Saved ${spatialState.reviewed}/${spatialState.total} human reviews.`} Changed objects and engineering rules still require review.</p>}
          <a href={fileUrl(jobId,'audit/review.html')} target="_blank" rel="noreferrer">Open map in a new window to zoom, inspect and annotate</a>
          <iframe data-media-reveal title="Conversion map and quality review" src={fileUrl(jobId,'audit/review.html')} loading="lazy" />
          <p>Upload annotations exported from the review map to calculate stratified validation metrics:</p>
          <input aria-label="Import human annotations" type="file" accept=".json" onChange={async event => {if (!event.target.files[0]) return; try{setEvaluation(await evaluateLabels(jobId,event.target.files[0]))}catch(e){setEvaluation({error:e.message})}}} />
          {evaluation && <pre role="status">{JSON.stringify(evaluation,null,2)}</pre>}
        </BorderGlow><PageNext backTarget="delivery-evidence" backLabel="Capabilities and evidence" target="network-anatomy" label="Eight-layer network" /></Slide>}
        <Slide id="network-anatomy" data-page-screen data-motion-scene><SceneHeading>Asset network</SceneHeading>
        <div className="result-grid">
          <BorderGlow as="section" className="layer-result-card" data-scene-card>
            <div className="result-card-title"><div><small>DELIVERY STRUCTURE</small><h2>Eight-layer network</h2></div><span>8 STANDARD LAYERS</span></div>
            <div className="layer-bars">
              {layerOrder.map((layer, index) => (
                <div key={layer}>
                  <span>{String(index + 1).padStart(2, '0')}</span>
                  <b>{layer}</b>
                  <i><em style={{ width: `${Math.max(layerCounts[layer] ? 4 : 0, layerCounts[layer] / maxLayer * 100)}%` }} /></i>
                  <strong title={manifest?.layer_absence_reasons?.[layer] || undefined}>{layerCounts[layer] ?? '—'}</strong>
                </div>
              ))}
            </div>
            <div className="layer-note"><ShieldCheck size={14} /> Empty layers retain the standard schema without adding artificial features.</div>
          </BorderGlow>

          <BorderGlow as="section" className="audit-card" data-scene-card>
            <div className="result-card-title"><div><small>EVIDENCE BOUNDARY</small><h2>Validation summary</h2></div><span>{health.available === false ? 'UNAVAILABLE' : 'GENERATED'}</span></div>
            <dl>
              <div><dt>Source CAD entities</dt><dd>{counters.cad_entities_total ?? result.total_primitives ?? '—'}</dd></div>
              <div><dt>Retained annotations</dt><dd>{result.total_annotations ?? counters.annotations ?? '—'}</dd></div>
              <div><dt>Features requiring review</dt><dd>{unresolved.review_feature_count ?? result.total_review_features ?? '—'}</dd></div>
              <div><dt>Semantic review queue</dt><dd>{unresolved.review_queue_count ?? counters.review_required ?? '—'}</dd></div>
              <div><dt>Validation errors</dt><dd>{counters.validation_errors ?? health.error_analysis?.total_errors ?? '—'}</dd></div>
              <div><dt>Source CRS</dt><dd>{crs.source_epsg ? `EPSG:${crs.source_epsg}` : 'Not declared'}</dd></div>
              <div><dt>Target CRS</dt><dd>{crs.target_epsg ? `EPSG:${crs.target_epsg}` : 'Not transformed'}</dd></div>
            </dl>
            <div className="audit-warning"><AlertTriangle size={15} /><p><b>Validation scope</b><span>Automated rule and structural checks are complete. Expert sampling is still needed where full-drawing ground truth is unavailable.</span></p></div>
            {reportFile && <a className="report-link" href={fileUrl(jobId, reportFile)} target="_blank" rel="noreferrer">Open full audit report <ArrowRight size={15} /></a>}
          </BorderGlow>
        </div>

        <PageNext backTarget={outputFiles.includes('audit/review.html') ? 'spatial-review' : 'delivery-evidence'} backLabel={outputFiles.includes('audit/review.html') ? 'Map and quality review' : 'Capabilities and evidence'} target="smart-review" label="Engineering review" />
        </Slide>
        <Slide id="smart-review" data-page-screen data-motion-scene><SceneHeading>Engineering review</SceneHeading>
          <ReviewWorkbench jobId={jobId} />
          <PageNext backTarget="network-anatomy" backLabel="Eight-layer network" target="assisted-design" label="Assisted design" />
        </Slide>
        <Slide id="assisted-design" data-page-screen data-motion-scene><SceneHeading>Agent-assisted design</SceneHeading>
          <DesignWorkbench jobId={jobId} />
          <PageNext backTarget="smart-review" backLabel="Engineering review" target="deliverables" label="Deliverables" />
        </Slide>
        <Slide id="deliverables" data-page-screen data-motion-scene><SceneHeading>The deliverables</SceneHeading>
        <BorderGlow as="section" className="downloads-card" data-scene-card>
          <div className="result-card-title"><div><small>OUTPUT ARTIFACTS</small><h2>Deliverables</h2></div><span>{outputFiles.length} FILES</span></div>
          <a className="report-link" href={`${API_ROOT}/jobs/${encodeURIComponent(jobId)}/bundle`}>Download delivery ZIP with project, layers, styles and audits</a>
          {outputFiles.includes('audit/source_evidence/index.html') && <a className="report-link" href={fileUrl(jobId, 'audit/source_evidence/index.html')} target="_blank" rel="noreferrer">Open source coordinates and dimension evidence by handle</a>}
          <div className={`topology-entry-state ${topologyView.tone}`}>
            <div><Network size={17} /><p><b>{topologyView.label}</b><span>{topologyView.reason}</span></p></div>
            {canOpenTopology(topologyState.status) ? (
              <Link className="report-link" to={`/topology/${encodeURIComponent(jobId)}`}>Open fibre topology workbench</Link>
            ) : topologyState.status === 'REGISTERED' || topologyState.status === 'FAILED' || topologyState.status === 'INVALID' ? (
              <button type="button" onClick={requestTopologyBuild} disabled={topologyState.building}>{topologyView.action}</button>
            ) : topologyState.status === 'NOT_CONFIGURED' ? (
              <Link className="report-link" to="/#intake">Add the five topology evidence sources</Link>
            ) : null}
            {topologyState.error && <small role="alert">{topologyState.error}</small>}
          </div>
          <div className="qgis-build"><p>QGIS project build: {({ built: 'Built', completed: 'Built', failed: 'Failed', unavailable: 'Unavailable', skipped: 'Skipped' })[result.qgis_build?.status] || result.qgis_build?.status || 'Not requested'}</p>{(result.qgis_build?.message || result.qgis_build?.reason) && <details><summary>View build history</summary><pre>{result.qgis_build.message || result.qgis_build.reason}</pre></details>}</div>
          <div className="file-list">
            {outputFiles.length ? outputFiles.map((name) => (
              <a href={fileUrl(jobId, name)} key={name} download>
                <span>{fileIcon(name)}</span><p><b>{name.split('/').pop()}</b><small>{name.includes('/') ? name.slice(0, name.lastIndexOf('/')) : 'DELIVERY ROOT'}</small></p><ArrowDownToLine size={16} />
              </a>
            )) : <p className="empty-files">The service returned no downloadable artifacts.</p>}
          </div>
        </BorderGlow>

        <div className="result-actions">
          <Link className="new-conversion" to="/"><Plus size={16} /> New conversion</Link>
          <p>Elapsed: {Math.round(job?.elapsed_seconds || 0)} s / {job?.output_format?.toUpperCase()} / {job?.profile?.toUpperCase()}</p>
        </div>
        <PageNext to="/" label="Start another conversion" backTarget="assisted-design" backLabel="Assisted design" />
        </Slide>
      </div>
    </SlideDeck>
  )
}

export default ResultPage

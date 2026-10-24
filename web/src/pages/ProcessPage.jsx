import { useEffect, useMemo, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import { AlertTriangle, ArrowRight, Check, Clock3, Cpu, FileCode2, LoaderCircle, ScrollText, ShieldCheck } from 'lucide-react'
import { AppHeader } from '../App'
import PageNext from '../components/PageNext'
import BorderGlow from '../components/BorderGlow'
import SceneHeading from '../components/SceneHeading'
import usePageMotion from '../components/usePageMotion'
import { SlideDeck, Slide } from '../components/SlideDeck'
import { getJob, cancelJob } from '../api'

const stages = [
  [8, 'Parse CAD', 'Read layers, blocks, text, tables and source handles'],
  [24, 'Separate drawing regions', 'Separate physical plans, schematics, legends, tables and borders'],
  [41, 'Map semantics', 'Map drawing evidence to eight telecom asset layers'],
  [66, 'Rebuild topology', 'Resolve endpoints, branches, attachments and verified small gaps'],
  [83, 'Coordinates and attributes', 'Apply declared coordinate systems and sourced project fields'],
  [93, 'Write GIS', 'Write GeoPackage / Shapefile / GeoJSON'],
  [98, 'Quality and audit', 'Export structural checks, review queues and evidence reports'],
]

function timeLabel(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return 'Estimating'
  if (seconds < 60) return `About ${Math.max(1, Math.round(seconds))} s`
  return `About ${Math.ceil(seconds / 60)} min`
}

function ProcessPage() {
  usePageMotion('.process-page')
  const { jobId } = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const [job, setJob] = useState(location.state?.initialJob || null)
  const [requestError, setRequestError] = useState('')

  useEffect(() => {
    let cancelled = false
    let timer
    const poll = async () => {
      try {
        const snapshot = await getJob(jobId)
        if (cancelled) return
        setJob(snapshot)
        setRequestError('')
        if (!['completed', 'failed', 'cancelled'].includes(snapshot.status)) {
          timer = window.setTimeout(poll, 1100)
        }
      } catch (error) {
        if (cancelled) return
        setRequestError(error.message)
        timer = window.setTimeout(poll, 2500)
      }
    }
    poll()
    return () => { cancelled = true; window.clearTimeout(timer) }
  }, [jobId])

  const eta = useMemo(() => {
    if (!job || job.status === 'queued' || job.progress < 8) return 'Waiting for progress'
    if (job.status === 'completed') return 'Complete'
    if (['failed', 'cancelled'].includes(job.status)) return 'Stopped'
    const elapsed = Number(job.elapsed_seconds || 0)
    return timeLabel((elapsed / Math.max(job.progress, 1)) * (100 - job.progress))
  }, [job])

  const statusLabel = ({ queued: 'Queued', running: 'Processing', completed: 'Complete', failed: 'Failed', cancelled: 'Cancelled' })[job?.status] || 'Connecting'
  const rulesFallback = job?.result?.stats?.llm_context?.status === 'rules_fallback' || job?.logs?.some(row => row.message.includes('已自动改用既有规则'))

  return (
    <SlideDeck className="process-page" ids={['process-overview', 'process-details']}>
      <AppHeader current={2} minimal />
      <div className="process-shell">
        <Slide id="process-overview" data-page-screen data-first-screen>
        <div className="process-heading">
          <div><span className="page-kicker">SEMANTIC RECONSTRUCTION</span><h1 className="hero-title"><span className="title-mask"><span className="title-line">{job?.status === 'completed' ? <>Drawing converted.<br />Ready for review.</> : ['failed', 'cancelled'].includes(job?.status) ? <>Conversion stopped.<br />Run history saved.</> : <>Rebuilding your drawing<br />as a network.</>}</span></span></h1></div>
          <div className={`job-state ${job?.status || 'loading'}`}><i />{statusLabel}</div>
        </div>

        <div className="process-layout" data-hero-reveal>
          <section className="process-visual-card">
            <div className="pipeline-graphic" data-parallax aria-hidden="true"><span>CAD</span><i /><span>SEMANTIC</span><i /><span>GIS</span></div>
            <p className="pipeline-caption">Pipeline overview / Live status comes from server logs</p>
            {job?.status === 'running' && <div className="scan-band" />}
            <div className="visual-label"><span>PIPELINE STATUS</span><b>{job?.message || 'Connecting to the conversion service'}</b></div>
            <div className="coordinate-readout">SOURCE EVIDENCE / HANDLE / TOPOLOGY</div>
          </section>

          <section className="progress-card">
            <div className="job-file">
              <FileCode2 size={18} />
              <p><b>{job?.input_name || jobId}</b><span>{job?.profile || 'auto'} profile / {job?.output_format || 'gpkg'}</span></p>
              <code>{jobId?.slice(-8)}</code>
            </div>

            <div className="progress-number"><strong>{job?.progress ?? 0}</strong><span>%</span></div>
            <div className="real-progress"><i style={{ width: `${job?.progress ?? 0}%` }} /></div>
            <div className="progress-facts">
              <p><Clock3 size={14} /><span><small>Estimated time remaining</small><b>{eta}</b></span></p>
              <p><Cpu size={14} /><span><small>Processing mode</small><b>{rulesFallback ? 'Model unavailable / Using rules' : job?.enable_llm ? `Rules + ${job.llm_provider === 'api' ? 'API' : 'local'} evidence checks when available` : 'Rules only / Offline'}</b></span></p>
            </div>

            {['queued','running'].includes(job?.status) && <button type="button" onClick={() => cancelJob(jobId).then(setJob).catch(e => setRequestError(e.message))}>Cancel after the current stage</button>}
            {job?.status === 'completed' && (
              <button className="result-button" onClick={() => navigate(`/result/${jobId}`, { state: { job } })}>View conversion results <ArrowRight size={17} /></button>
            )}
            {['failed', 'cancelled'].includes(job?.status) && (
              <div className="job-failed"><AlertTriangle size={17} /><p><b>Conversion did not complete</b><span>{job.error || job.message}</span></p></div>
            )}
            {requestError && <div className="connection-warning"><AlertTriangle size={14} /> {requestError} / Reconnecting.</div>}
          </section>
        </div>

        <PageNext target="process-details" label="Stages and run history" />
        </Slide>
        <Slide id="process-details" data-page-screen data-second-screen data-motion-scene>
        <SceneHeading>Inside the pipeline</SceneHeading>
        <div className="process-detail-grid">
          <BorderGlow as="section" className="stage-card" data-scene-card>
            <div className="card-title"><ShieldCheck size={16} /><span>Pipeline stages</span><small>Based on server progress</small></div>
            <div className="stage-list">
              {stages.map(([threshold, title, detail], index) => {
                const done = (job?.progress || 0) >= (stages[index + 1]?.[0] || 100) || job?.status === 'completed'
                const active = job?.status === 'running' && !done && (job?.progress || 0) >= threshold
                return (
                  <div className={`${done ? 'done' : ''} ${active ? 'active' : ''}`} key={title}>
                    <span>{done ? <Check size={12} /> : active ? <LoaderCircle size={12} /> : String(index + 1).padStart(2, '0')}</span>
                    <p><b>{title}</b><small>{detail}</small></p>
                  </div>
                )
              })}
            </div>
          </BorderGlow>

          <BorderGlow as="section" className="log-card" data-scene-card>
            <div className="card-title"><ScrollText size={16} /><span>Run history</span><small>{job?.logs?.length || 0} EVENTS</small></div>
            <div className="log-stream">
              {(job?.logs || []).map((row, index) => (
                <div key={`${row.at}-${index}`}><time>{new Date(row.at).toLocaleTimeString('en-GB', { hour12: false })}</time><p>{row.message}</p></div>
              ))}
              {!job?.logs?.length && <div><time>--:--:--</time><p>Waiting for server events…</p></div>}
            </div>
          </BorderGlow>
        </div>

        <div className="process-footnote">
          <p><ShieldCheck size={14} /> Automatic acceptance is recorded separately from human validation. Review candidates appear with the results.</p>
          {['failed', 'cancelled'].includes(job?.status) && <Link to="/">Return to setup <ArrowRight size={14} /></Link>}
        </div>
        <PageNext to={['failed', 'cancelled'].includes(job?.status) ? '/' : `/result/${jobId}`} disabled={!['completed', 'failed', 'cancelled'].includes(job?.status)} label={['failed', 'cancelled'].includes(job?.status) ? 'Configure another run' : job?.status === 'completed' ? 'View conversion results' : 'View results when complete'} backTarget="process-overview" backLabel="Conversion progress" />
        </Slide>
      </div>
    </SlideDeck>
  )
}

export default ProcessPage

import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ArrowRight, FileCode2, Upload, RotateCw } from 'lucide-react'
import { createJob, getHealth, inspectDrawing } from '../api'
import { canConvert, conversionLabel } from '../drawingInspection'
import AgentService from './AgentService'
import BorderGlow from './BorderGlow'

export default function CadIntake() {
  const navigate = useNavigate()
  const fileInput = useRef(null)
  const sequence = useRef(0)
  const sourceEdited = useRef(false)
  const [mode, setMode] = useState('upload')
  const [file, setFile] = useState(null)
  const [path, setPath] = useState('')
  const [profile, setProfile] = useState('auto')
  const [format, setFormat] = useState('gpkg')
  const [sourceEpsg, setSourceEpsg] = useState('')
  const [targetEpsg, setTargetEpsg] = useState('')
  const [inspection, setInspection] = useState(null)
  const [phase, setPhase] = useState('idle')
  const [retry, setRetry] = useState(0)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [offline, setOffline] = useState(false)
  const [agentReady, setAgentReady] = useState(false)
  const [enableAgent, setEnableAgent] = useState(false)
  const hasInput = mode === 'upload' ? Boolean(file) : /\.(dwg|dxf)$/i.test(path.trim())
  const ready = canConvert({ hasInput, phase, submitting: busy, offline })

  useEffect(() => { getHealth().then(() => setOffline(false)).catch(() => setOffline(true)) }, [retry])
  useEffect(() => {
    const id = ++sequence.current
    let active = true
    if (!hasInput) return undefined
    const timer = setTimeout(() => {
      setPhase('reading')
      inspectDrawing(mode === 'upload' ? { file } : { inputPath: path.trim() }).then(data => {
        if (!active || id !== sequence.current) return
        setInspection(data)
        if (!sourceEdited.current) setSourceEpsg(data.source_epsg ? String(data.source_epsg) : '')
        setPhase('ready'); setError('')
      }).catch(requestError => {
        if (!active || id !== sequence.current) return
        setPhase('error'); setError(requestError.message)
      })
    }, 350)
    return () => { active = false; clearTimeout(timer) }
  }, [file, path, mode, retry, hasInput])

  function reset() {
    ++sequence.current
    setInspection(null); setPhase('idle'); setError(''); setSourceEpsg(''); setTargetEpsg('')
    sourceEdited.current = false
  }
  function acceptFile(candidate) {
    reset()
    if (!candidate || !/\.(dwg|dxf)$/i.test(candidate.name)) {
      setFile(null); setError('Choose a DWG or DXF drawing.'); return
    }
    setPhase('reading')
    setFile(candidate)
    // Selecting the same file again is an explicit retry, too.
    setRetry(value => value + 1)
  }
  async function submit(event) {
    event.preventDefault()
    if (!ready) return
    setBusy(true); setError('')
    try {
      const job = await createJob({ file: mode === 'upload' ? file : undefined,
        inputPath: mode === 'path' ? path.trim() : undefined, profile, outputFormat: format,
        sourceEpsg, targetEpsg, enableLlm: enableAgent && agentReady, llmProvider: 'server', llmModel: 'server' })
      navigate(`/process/${job.job_id}`, { state: { initialJob: job } })
    } catch (requestError) { setError(requestError.message); setBusy(false) }
  }
  const location = inspection?.location_evidence
  const context = inspection?.source_context
  return <BorderGlow as="form" data-scene-card backgroundColor="#1b142be8" borderRadius={20} className="cad-intake workflow-column" onSubmit={submit} aria-labelledby="cad-intake-title">
    <header className="workflow-heading"><FileCode2 size={25} /><h2 id="cad-intake-title">Build GIS from CAD</h2></header>
    <p className="workflow-intro">从 DWG 或 DXF 中提取八层业务对象，保留原图证据，继续审查网络、比较设计方案。</p>
    <ol className="workflow-path"><li>选择图纸</li><li>识别转换</li><li>审查设计</li><li>复核交付</li></ol>
    <div className="mode-switch">
      <button type="button" className={mode === 'upload' ? 'active' : ''} onClick={() => { if (mode !== 'upload') { reset(); setMode('upload') } }}>Upload drawing</button>
      <button type="button" className={mode === 'path' ? 'active' : ''} onClick={() => { if (mode !== 'path') { reset(); setMode('path') } }}>Local file path</button>
    </div>
    {mode === 'upload' ? <div className="drawing-drop" onDragOver={event => event.preventDefault()} onDrop={event => { event.preventDefault(); acceptFile(event.dataTransfer.files[0]) }}>
      <input ref={fileInput} type="file" accept=".dwg,.dxf" aria-label="Choose CAD drawing" onChange={event => acceptFile(event.target.files[0])} />
      <button type="button" onClick={() => fileInput.current.click()}><Upload size={26} /><b>{file?.name || 'Choose CAD drawing'}</b><span>{file ? '点击更换图纸，或将文件拖放至此' : '支持 DWG / DXF，可直接拖放文件。'}</span></button>
    </div> : <label className="form-field"><span>Drawing path accessible to the server</span><input value={path} onChange={event => { reset(); setPath(event.target.value); if (/\.(dwg|dxf)$/i.test(event.target.value.trim())) setPhase('reading') }} placeholder="D:\\drawings\\network.dwg" /></label>}
    <section className={`drawing-inspection ${phase}`} aria-label="Drawing inspection" aria-busy={phase === 'reading'}>
      <strong role="status">{phase === 'ready' ? 'Inspection complete. Ready to convert.' : phase === 'reading' ? 'Inspecting region, coordinates and drawing content…' : phase === 'error' ? 'Inspection incomplete' : 'Select a drawing to start inspection'}</strong>
      {inspection && <><dl>
        <div><dt>Region evidence</dt><dd>{location?.region?.label || 'No explicit region found'}</dd></div>
        {context?.filename && <div><dt>Project label candidate</dt><dd>{context.filename.project_label_candidate} · 来自文件名，待核对</dd></div>}
        {context?.country_region && <div><dt>Country / region candidate</dt><dd>{context.country_region.candidates.map(item => item.name).join(' / ') || '尚无可靠候选'} · {context.country_region.status === 'FILENAME_COORDINATE_CONFLICT' ? '与文件名冲突，请复核' : '按图纸坐标初筛，业务规则仍需图内证据'}</dd></div>}
        <div><dt>Coordinate system</dt><dd>{inspection.source_epsg ? `EPSG:${inspection.source_epsg}` : 'Not declared. Original coordinates can be retained.'}</dd></div>
        <div><dt>Orientation</dt><dd>{location?.orientation?.label || 'No explicit north direction found'}</dd></div>
        {location?.anchor && <div><dt>Drawing anchor</dt><dd>Longitude {location.anchor.longitude}°, latitude {location.anchor.latitude}°</dd></div>}
      </dl><details><summary>Inspection evidence</summary><p>{inspection.note}</p>
        {location?.region?.source_refs?.length > 0 && <p>Region sources: {location.region.source_refs.join('，')}</p>}
        {location?.orientation?.source_refs?.length > 0 && <p>North sources: {location.orientation.source_refs.join('，')}</p>}
        <p>{inspection.source_audit?.summary_text}</p>
        <ul>{inspection.source_audit?.warnings?.map(item => <li key={item.code}>{item.message} {item.required_action}</li>)}</ul>
      </details></>}
      {phase === 'error' && <button type="button" onClick={() => { setPhase('reading'); setRetry(value => value + 1) }}><RotateCw size={16} />Retry inspection</button>}
    </section>
    <div className="form-grid">
      <label className="form-field"><span>Business rules</span><select value={profile} onChange={event => setProfile(event.target.value)}><option value="auto">Detect from drawing</option><option value="morocco">Morocco</option><option value="indonesia">Indonesia</option></select></label>
      <label className="form-field"><span>Output format</span><select value={format} onChange={event => setFormat(event.target.value)}><option value="gpkg">GeoPackage + 8 SHP layers</option><option value="shapefile">8-layer Shapefile</option><option value="geojson">GeoJSON</option></select></label>
    </div>
    <details className="coordinate-settings"><summary>Coordinate settings</summary><p>未声明坐标系时保留原始坐标；手动填写源 EPSG 将覆盖自动识别结果。地区名称本身不能确定坐标系。</p>
      <div className="form-grid"><label className="form-field"><span>Source EPSG</span><input inputMode="numeric" value={sourceEpsg} onChange={event => { sourceEdited.current = true; setSourceEpsg(event.target.value.replace(/\D/g, '')) }} placeholder="Leave blank if unknown" /></label><label className="form-field"><span>Target EPSG</span><input inputMode="numeric" value={targetEpsg} onChange={event => setTargetEpsg(event.target.value.replace(/\D/g, ''))} placeholder="Keep source CRS" /></label></div>
    </details>
    <details className="agent-options"><summary>Agent-assisted semantic review</summary><AgentService onReady={setAgentReady} /><label className="plain-check"><input type="checkbox" checked={enableAgent} disabled={!agentReady} onChange={event => setEnableAgent(event.target.checked)} />将所选对象的证据发送给已连接的 Agent，辅助判断业务含义。</label><p>转换规则可独立运行。完成后可请 Agent 解释问题、提出修改建议，再用规则复核修订结果。</p></details>
    {error && <p className="form-error" role="alert">{error}</p>}
    {offline && <p className="form-error" role="alert">Engineering service unavailable. Start the service, then retry inspection.</p>}
    <button className="submit-job" type="submit" disabled={!ready}>{conversionLabel(phase, busy)}<ArrowRight size={18} /></button>
  </BorderGlow>
}

import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  ArrowRight,
  Check,
  ChevronDown,
  Cpu,
  FileCode2,
  Globe2,
  Layers3,
  Network,
  ShieldCheck,
  Sparkles,
  Upload,
  X,
} from 'lucide-react'
import { AppHeader } from '../App'
import PageNext from '../components/PageNext'
import ModelSetup from '../components/ModelSetup'
import ApiModelSetup from '../components/ApiModelSetup'
import BorderGlow from '../components/BorderGlow'
import RuntimeStatus from '../components/RuntimeStatus'
import TopologyProjectWizard from '../components/TopologyProjectWizard'
import SceneHeading, { OpeningSequence } from '../components/SceneHeading'
import usePageMotion from '../components/usePageMotion'
import { SlideDeck, Slide } from '../components/SlideDeck'
import { createJob, getHealth, getModels, getRuntimeStatus, inspectDrawing } from '../api'

const formats = [
  { value: 'gpkg', title: 'GeoPackage + 八层 SHP', meta: '推荐 · 标准交付目录' },
  { value: 'shapefile', title: '八层 Shapefile', meta: 'Shape / QML 兼容' },
  { value: 'geojson', title: 'GeoJSON', meta: '轻量单文件' },
]

function StartPage() {
  usePageMotion('.start-page')
  const navigate = useNavigate()
  const fileRef = useRef(null)
  const [inputMode, setInputMode] = useState('upload')
  const [file, setFile] = useState(null)
  const [inputPath, setInputPath] = useState('')
  const [profile, setProfile] = useState('auto')
  const [outputFormat, setOutputFormat] = useState('gpkg')
  const [sourceEpsg, setSourceEpsg] = useState('')
  const [targetEpsg, setTargetEpsg] = useState('')
  const [enableLlm, setEnableLlm] = useState(false)
  const [llmProvider, setLlmProvider] = useState('ollama')
  const [apiConfig, setApiConfig] = useState({baseUrl: '', apiKey: '', model: ''})
  const [llmModel, setLlmModel] = useState('qwen3:1.7b')
  const [models, setModels] = useState([])
  const [crsNote, setCrsNote] = useState('选择文件后自动读取内嵌 CRS 声明')
  const inspectSequence = useRef(0)
  const sourceEdited = useRef(false)
  const [keepLegend, setKeepLegend] = useState(false)
  const [dragging, setDragging] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const [service, setService] = useState({ status: 'checking', llm: null })
  const [runtime, setRuntime] = useState(null)
  const [runtimeLoading, setRuntimeLoading] = useState(true)
  const [runtimeError, setRuntimeError] = useState('')

  const refreshRuntime = ({ probe = false } = {}) => {
    setRuntimeLoading(true)
    setRuntimeError('')
    getRuntimeStatus({ probe })
      .then(setRuntime)
      .catch((runtimeRequestError) => setRuntimeError(runtimeRequestError.message))
      .finally(() => setRuntimeLoading(false))
  }

  useEffect(() => {
    getModels().then(data => setModels(data.models || [])).catch(() => {})
    getHealth().then(setService).catch(() => setService({ status: 'offline', llm: null }))
    getRuntimeStatus()
      .then(setRuntime)
      .catch((runtimeRequestError) => setRuntimeError(runtimeRequestError.message))
      .finally(() => setRuntimeLoading(false))
  }, [])

  useEffect(() => {
    const seq = ++inspectSequence.current
    let cancelled = false
    const candidate = inputMode === 'upload' ? {file} : {inputPath: inputPath.trim()}
    if (!(candidate.file || /\.(dwg|dxf)$/i.test(candidate.inputPath || ''))) return
    const timer = setTimeout(() => {
      setCrsNote('正在读取图纸 CRS 声明…')
      inspectDrawing(candidate).then(data => {
        if (cancelled || seq !== inspectSequence.current) return
        if (!sourceEdited.current) setSourceEpsg(data.source_epsg ? String(data.source_epsg) : '')
        setCrsNote((data.note || '未发现明确 CRS，保持未知') + (data.reviewed_drawing ? `；已匹配审核规则：${data.reviewed_drawing.name}` : ''))
      }).catch(e => { if (!cancelled && seq === inspectSequence.current) setCrsNote(e.message) })
    }, 400)
    return () => { cancelled = true; clearTimeout(timer) }
  }, [file,inputMode,inputPath])

  const ready = useMemo(
    () => inputMode === 'upload' ? Boolean(file) : /\.(dwg|dxf)$/i.test(inputPath.trim()),
    [file, inputMode, inputPath],
  )

  const resetCrs = () => {
    ++inspectSequence.current
    sourceEdited.current = false
    setSourceEpsg('')
    setTargetEpsg('')
    setCrsNote('选择文件后自动读取内嵌 CRS 声明')
  }

  const chooseMode = mode => {
    if (mode !== inputMode) { resetCrs(); setInputMode(mode) }
  }

  const acceptFile = (candidate) => {
    if (!candidate) return
    if (!/\.(dwg|dxf)$/i.test(candidate.name)) {
      setError('只接受 .dwg 或 .dxf 文件。')
      return
    }
    setError('')
    resetCrs()
    setFile(candidate)
  }

  const submit = async (event) => {
    event.preventDefault()
    if (!ready || submitting) return
    setSubmitting(true)
    setError('')
    try {
      const job = await createJob({
        file: inputMode === 'upload' ? file : undefined,
        inputPath: inputMode === 'path' ? inputPath.trim() : undefined,
        outputFormat,
        profile,
        sourceEpsg,
        targetEpsg,
        enableLlm,
        llmModel: llmProvider === 'api' ? apiConfig.model : llmModel,
        llmProvider,
        apiBaseUrl: llmProvider === 'api' ? apiConfig.baseUrl : undefined,
        apiKey: llmProvider === 'api' ? apiConfig.apiKey : undefined,
        keepLegend,
      })
      navigate(`/process/${job.job_id}`, { state: { initialJob: job } })
    } catch (requestError) {
      setError(requestError.message)
      setSubmitting(false)
    }
  }

  return (
    <SlideDeck className="start-page" ids={['overview', 'intake', 'team']}>
      <OpeningSequence />
      <div className="start-grid" aria-hidden="true" />
      <AppHeader current={1} />

      <Slide className="start-content overview-screen" id="overview" data-page-screen data-first-screen>
        <div className="start-story">
          <div className="eyebrow"><span /> FTTH NETWORK INTELLIGENCE</div>
          <h1 className="hero-title"><span className="title-mask"><span className="title-line">让 CAD 几何，</span></span><span className="title-mask"><em className="title-line">成为网络事实。</em></span></h1>
          <p data-hero-reveal>FiberWeave 不只搬运格式。它把图层、图例、文字、块属性与拓扑关系组织成可追溯证据，再生成可在 GIS 中核验的八层通信网络。</p>
          <div className="start-signals" data-hero-reveal>
            <div><Layers3 size={17} /><b>8 LAYERS</b><span>标准业务图层</span></div>
            <div><Network size={17} /><b>TRACE</b><span>源证据贯穿结果</span></div>
            <div><ShieldCheck size={17} /><b>NULL</b><span>无证据不编造</span></div>
          </div>
        </div>
        <PageNext target="intake" label="创建转换任务" />
      </Slide>

      <Slide className="intake-screen" id="intake" data-page-screen data-second-screen data-motion-scene>
        <SceneHeading>Conversion studio</SceneHeading>
        <BorderGlow as="form" className="intake-card" data-scene-card onSubmit={submit}>
          <div className="intake-head">
            <div><small>PROJECT INTAKE</small><h2>创建工程任务</h2></div>
            <span className={`service-state ${service.status}`}><i /> {service.status === 'ok' ? 'ENGINE ONLINE' : service.status === 'offline' ? 'ENGINE OFFLINE' : 'CHECKING'}</span>
          </div>

          <RuntimeStatus status={runtime} loading={runtimeLoading} error={runtimeError} onRefresh={() => refreshRuntime({ probe: true })} />

          <TopologyProjectWizard />
          <div className="intake-workflow-divider">或从 CAD 建立八层 GIS</div>

          <div className="mode-switch" role="group" aria-label="输入方式">
            <BorderGlow as="button" borderRadius={8} glowRadius={12} type="button" aria-pressed={inputMode === 'upload'} className={`mode-option ${inputMode === 'upload' ? 'active' : ''}`} onClick={() => chooseMode('upload')}>上传文件</BorderGlow>
            <BorderGlow as="button" borderRadius={8} glowRadius={12} type="button" aria-pressed={inputMode === 'path'} className={`mode-option ${inputMode === 'path' ? 'active' : ''}`} onClick={() => chooseMode('path')}>服务器路径</BorderGlow>
          </div>

          {inputMode === 'upload' ? (
            <div
              className={`drop-zone ${dragging ? 'dragging' : ''} ${file ? 'has-file' : ''}`}
              onDragOver={(event) => { event.preventDefault(); setDragging(true) }}
              onDragLeave={() => setDragging(false)}
              onDrop={(event) => { event.preventDefault(); setDragging(false); acceptFile(event.dataTransfer.files?.[0]) }}
            >
              <input ref={fileRef} type="file" accept=".dwg,.dxf" onChange={(event) => acceptFile(event.target.files?.[0])} />
              {file ? (
                <div className="selected-file">
                  <span><FileCode2 size={24} /></span>
                  <p><b>{file.name}</b><small>{(file.size / 1_000_000).toFixed(2)} MB · 浏览器上传</small></p>
                  <button type="button" aria-label="移除文件" onClick={() => { resetCrs(); setFile(null); if (fileRef.current) fileRef.current.value = '' }}><X size={16} /></button>
                </div>
              ) : (
                <button type="button" className="drop-action" onClick={() => fileRef.current?.click()}>
                  <Upload size={22} /><b>拖放 DWG / DXF，或点击选择</b><small>文件将交给本机 CAD2GIS 服务处理</small>
                </button>
              )}
            </div>
          ) : (
            <label className="form-field path-field">
              <span>服务器本地 CAD 路径</span>
              <div><Globe2 size={16} /><input value={inputPath} onChange={(event) => { resetCrs(); setInputPath(event.target.value) }} placeholder="选择本机图纸路径，或使用文件上传" /></div>
              <small>路径必须对运行 Python 服务的机器可见。</small>
            </label>
          )}

          <div className="form-grid">
            <label className="form-field">
              <span>图纸证据 Profile</span>
              <div className="select-field">
                <select value={profile} onChange={(event) => setProfile(event.target.value)}>
                  <option value="auto">自动 / 保守模式</option>
                  <option value="morocco">Morocco · AGA</option>
                  <option value="indonesia">Indonesia · Gorontalo</option>
                </select><ChevronDown size={14} />
              </div>
            </label>
            <label className="form-field">
              <span>输出格式</span>
              <div className="select-field">
                <select value={outputFormat} onChange={(event) => setOutputFormat(event.target.value)}>
                  {formats.map((item) => <option value={item.value} key={item.value}>{item.title}</option>)}
                </select><ChevronDown size={14} />
              </div>
            </label>
            <label className="form-field">
              <span>源 CRS <em>未知请留空</em></span>
              <input inputMode="numeric" value={sourceEpsg} onChange={(event) => {sourceEdited.current = true; setSourceEpsg(event.target.value.replace(/\D/g, ''))}} placeholder="EPSG，例如 3857" />
            </label>
            <label className="form-field">
              <span>目标 CRS <em>可选</em></span>
              <input inputMode="numeric" value={targetEpsg} onChange={(event) => setTargetEpsg(event.target.value.replace(/\D/g, ''))} placeholder="EPSG，例如 4326" />
            </label>
          </div>

          <p role="status">{crsNote}</p>
          <div className="reasoning-config">
            <div className="reasoning-title"><Sparkles size={15} /><p><b>语义推理策略</b><small>规则优先，模型处理未解决语义与显式复核候选</small></p></div>
            <label className="switch-row model-strategy-row">
              <Cpu size={16} />
              <span><b>本地 Ollama 模型</b><small>源证据核验 · 陌生语义映射建议</small></span>
              <input type="checkbox" checked={enableLlm && llmProvider === 'ollama'} onChange={(event) => { setEnableLlm(event.target.checked); setLlmProvider('ollama') }} /><i />
            </label>
            {enableLlm && llmProvider === 'ollama' && <><select aria-label="离线模型" value={llmModel} onChange={event => setLlmModel(event.target.value)}>{models.map(m => <option key={m.id} value={m.id}>{m.label} · {m.installed ? '已安装' : '未安装'}</option>)}</select>
            <ModelSetup model={llmModel} models={models} refresh={() => getModels().then(data => setModels(data.models || []))} /></>}
            <label className="switch-row model-strategy-row">
              <Globe2 size={16} /><span><b>API 模型</b><small>选择服务与模型 · 在线核验证据与辅助复核</small></span>
              <input type="checkbox" checked={enableLlm && llmProvider === 'api'} onChange={event => { setEnableLlm(event.target.checked); setLlmProvider('api') }} /><i />
            </label>
            {enableLlm && llmProvider === 'api' && <ApiModelSetup value={apiConfig} onChange={setApiConfig} />}
            <label className="plain-check"><input type="checkbox" checked={keepLegend} onChange={(event) => setKeepLegend(event.target.checked)} /><span>{keepLegend && <Check size={12} />}保留图例区为内部解析证据</span></label>
            <p className="thinking-note">THINKING · 固定为证据约束模式：信息不足时返回“未知”，不会补造类型、编码或 CRS。</p>
          </div>

          {error && <p className="form-error">{error}</p>}
          <button className="submit-job" type="submit" disabled={!ready || submitting || service.status === 'offline'}>
            <span>{submitting ? '正在上传并创建任务' : '开始转换'}</span><ArrowRight size={18} />
          </button>
          <p className="format-note">当前输出：{formats.find((item) => item.value === outputFormat)?.meta}</p>
        </BorderGlow>
        <PageNext target="team" label="认识智绘融通" backTarget="overview" backLabel="回到介绍" />
      </Slide>

      <Slide className="team-panel" id="team" data-page-screen data-motion-scene>
        <div className="team-orbit team-orbit-one" data-parallax />
        <div className="team-orbit team-orbit-two" />
        <div className="team-panel-inner">
          <SceneHeading>The collective</SceneHeading>
          <div className="team-topline"><span>THE TEAM BEHIND FIBERWEAVE</span><span>TELECOM · GIS</span></div>
          <div className="team-copy" data-scene-card>
            <p>FiberWeave · 通信 CAD 到 GIS</p>
            <h2>智绘融通团队</h2>
            <h3>把图纸里的隐性知识，<br />变成可验证的空间网络。</h3>
          </div>
          <div className="team-followup" data-scene-card>
            <div className="team-principle"><Network size={20} /><p><b>Human insight × machine evidence</b><span>面向通信工程的 CAD 语义理解与 GIS 智能交付</span></p></div>
            <p className="product-scope">工作台覆盖 CAD 转换、证据复核、智能审查与辅助设计。候选方案经硬约束校验和人工审批后生成独立版本；QGIS 插件提供转换、空间复核与候选包审核入口。</p>
            <div className="project-credits" aria-label="Project credits">
              <a href="https://github.com/TiaoZhanBeiCadToGis" target="_blank" rel="noreferrer"><small>ENGINEERED BY</small><span>CAD2GIS Team <span aria-hidden="true">↗</span></span><em>Explore our GitHub</em></a>
              <a href="https://github.com/TiaoZhanBeiCadToGis/CAD2GIS-Fusion" target="_blank" rel="noreferrer"><small>PROJECT &amp; RELEASES</small><span>FiberWeave <span aria-hidden="true">↗</span></span><em>Source &amp; documentation</em></a>
            </div>
          </div>
          <PageNext backTarget="intake" backLabel="创建转换任务" />
        </div>
      </Slide>


    </SlideDeck>
  )
}

export default StartPage

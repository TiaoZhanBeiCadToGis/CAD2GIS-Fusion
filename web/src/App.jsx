import { Component, lazy, Suspense, useEffect, useState } from 'react'
import { BrowserRouter, Link, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { ArrowLeft, ArrowUpRight } from 'lucide-react'
import { createJob } from './api'
import StartPage from './pages/StartPage'
const ProcessPage = lazy(() => import('./pages/ProcessPage'))
const ResultPage = lazy(() => import('./pages/ResultPage'))
const FibreTopologyWorkbench = lazy(() => import('./components/FibreTopologyWorkbench'))
const Grainient = lazy(() => import('./components/Grainient'))
import { useSlideDeck } from './components/SlideContext'
import './App.css'
import './Experience.css'
import './components/Motion.css'
import './Typography.css'
import './Screens.css'

export function Brand({ compact = false }) {
  return (
    <Link className={`brand ${compact ? 'brand-compact' : ''}`} to="/" aria-label="FiberWeave 首页">
      <span className="brand-glyph" aria-hidden="true"><i /><i /><i /></span>
      <span>FIBER<em>WEAVE</em></span>
    </Link>
  )
}

export function AppHeader({ minimal = false }) {
  const deck = useSlideDeck()
  return (
    <div className="header-slot"><header className={`app-header ${minimal ? 'minimal' : ''} ${(deck && deck.activeId !== deck.ids[0]) ? 'is-floating' : ''}`}>
      <Brand />
      <nav className="route-steps" aria-label="网站导航">
        {[
          ['overview', 'OVERVIEW'],
          ['intake', 'START'],
          ['team', 'TEAM'],
        ].map(([id, label]) => (
          <Link key={id} to={`/#${id}`} aria-current={deck?.activeId === id ? 'page' : undefined} className={deck?.activeId === id ? 'current' : ''}>
            {label}
          </Link>
        ))}
      </nav>
      {minimal ? (
        <Link className="header-action" to="/"><ArrowLeft size={15} /> 新建任务</Link>
      ) : (
        <Link className="header-action" to="/#intake">启动工作台 <ArrowUpRight size={15} /></Link>
      )}
    </header></div>
  )
}

function RoutePosition() {
  const { pathname } = useLocation()
  useEffect(() => { window.scrollTo({ top: 0, behavior: 'instant' }) }, [pathname])
  return null
}

function WebMcpBridge() {
  const navigate = useNavigate()
  useEffect(() => {
    const context = document.modelContext
    if (!context?.registerTool) return undefined
    const lifecycle = new AbortController()
    const tool = {
      name: 'start_local_cad2gis_conversion',
      title: 'Start local CAD2GIS conversion',
      description: 'Start a real FiberWeave conversion from a CAD file path already available on the local server, then open its process page.',
      inputSchema: {
        type: 'object',
        properties: {
          inputPath: { type: 'string', description: 'Absolute local .dwg or .dxf path visible to the FiberWeave service.' },
          outputFormat: { type: 'string', enum: ['gpkg', 'shapefile', 'geojson'], default: 'gpkg' },
          profile: { type: 'string', enum: ['auto', 'morocco', 'indonesia'], default: 'auto' },
          sourceEpsg: { type: 'integer', minimum: 1 },
          targetEpsg: { type: 'integer', minimum: 1 },
          enableLlm: { type: 'boolean', default: false },
          llmModel: { type: 'string' },
        },
        required: ['inputPath'],
        additionalProperties: false,
      },
      annotations: { readOnlyHint: false, untrustedContentHint: true },
      async execute(input) {
        if (!input?.inputPath || !/\.(dwg|dxf)$/i.test(input.inputPath)) {
          throw new Error('inputPath must point to a .dwg or .dxf file')
        }
        const job = await createJob({
          inputPath: input.inputPath,
          outputFormat: input.outputFormat || 'gpkg',
          profile: input.profile || 'auto',
          sourceEpsg: input.sourceEpsg,
          targetEpsg: input.targetEpsg,
          enableLlm: Boolean(input.enableLlm),
          llmModel: input.llmModel,
        })
        navigate(`/process/${job.job_id}`)
        return { jobId: job.job_id, status: job.status, processPath: `/process/${job.job_id}` }
      },
    }
    try {
      Promise.resolve(context.registerTool(tool, { signal: lifecycle.signal })).catch(() => {})
    } catch {
      return undefined
    }
    return () => lifecycle.abort()
  }, [navigate])
  return null
}

class WorkbenchBoundary extends Component {
  state = { error: null }
  static getDerivedStateFromError(error) { return { error } }
  render() {
    if (this.state.error) return <main style={{padding:40}}><h1>页面显示出现问题</h1><p>后台任务不会因页面错误而停止。刷新可重新读取任务状态。</p><pre>{this.state.error.message}</pre><button onClick={() => window.location.reload()}>重新读取</button><a href="/">返回转换入口</a></main>
    return this.props.children
  }
}

function App() {
  const [backgroundReady, setBackgroundReady] = useState(false)
  useEffect(() => {
    // Keep shader compilation out of the critical first paint/opening.
    const timer = setTimeout(() => setBackgroundReady(true), 3000)
    return () => clearTimeout(timer)
  }, [])
  return (
    <BrowserRouter>
      <div className="app-background" aria-hidden="true"><Suspense fallback={null}>{backgroundReady && <Grainient color1="#a69fff" color2="#5227FF" color3="#B497CF" colorBalance={-0.09} warpSpeed={6} />}</Suspense><div className="background-shade" /></div>
      <WorkbenchBoundary><RoutePosition /><WebMcpBridge />
      <Suspense fallback={<div role="status" style={{padding:40}}>正在加载工作台…</div>}><Routes>
        <Route path="/" element={<StartPage />} />
        <Route path="/process/:jobId" element={<ProcessPage />} />
        <Route path="/result/:jobId" element={<ResultPage />} />
        <Route path="/topology/:jobId" element={<FibreTopologyWorkbench />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes></Suspense></WorkbenchBoundary>
    </BrowserRouter>
  )
}

export default App

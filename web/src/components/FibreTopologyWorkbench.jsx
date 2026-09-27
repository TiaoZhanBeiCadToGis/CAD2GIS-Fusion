import { useDeferredValue, useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  AlertTriangle,
  ArrowLeft,
  Cable,
  ChevronRight,
  Database,
  FileSearch,
  Layers3,
  Network,
  RefreshCw,
  Route as RouteIcon,
  Search,
} from 'lucide-react'
import {
  getFibreMatrix,
  getTopologyCorridor,
  getTopologyObject,
  getTopologyOverview,
  getTopologyQuality,
  searchTopology,
  traceFibre,
} from '../api'
import { buildTopologyTree, capacityBuckets, fibreCellState } from '../fibreTopology'
import './FibreTopologyWorkbench.css'


const TABS = [
  ['details', '详情'],
  ['route', '光路'],
  ['evidence', '证据'],
  ['issues', '问题'],
]

function EmptyState({ children }) {
  return <div className="ft-empty">{children}</div>
}

function TopologyTree({ overview, selectedCode, onSelect }) {
  const tree = useMemo(() => buildTopologyTree(overview), [overview])
  const grouped = useMemo(() => {
    const result = new Map()
    for (const edge of tree.edges) {
      if (!result.has(edge.origin)) result.set(edge.origin, [])
      result.get(edge.origin).push(edge)
    }
    return [...result.entries()]
  }, [tree])
  return (
    <div className="ft-tree" role="tree" aria-label="物理拓扑树">
      {grouped.map(([origin, edges]) => (
        <section key={origin}>
          <div className="ft-tree-node"><Network size={14} /><b>{origin}</b></div>
          {edges.map((edge) => (
            <button
              type="button"
              role="treeitem"
              aria-selected={selectedCode === edge.code}
              className={selectedCode === edge.code ? 'selected' : ''}
              key={edge.id}
              onClick={() => onSelect(edge.code)}
            >
              <Cable size={14} />
              <span><b>{edge.code}</b><small>{edge.extremity}</small></span>
              <ChevronRight size={13} />
            </button>
          ))}
        </section>
      ))}
    </div>
  )
}

function TopologyCanvas({ overview, corridor, selectedCode, trace }) {
  const visibleEdges = useMemo(() => {
    const corridorCodes = new Set((corridor?.members || []).map((item) => item.cable_code))
    const traceCodes = new Set((trace?.members || []).map((item) => item.object_code))
    const weighted = [...(overview?.edges || [])].sort((a, b) => {
      const score = (edge) => (edge.cable_code === selectedCode ? 3 : corridorCodes.has(edge.cable_code) ? 2 : traceCodes.has(edge.cable_code) ? 1 : 0)
      return score(b) - score(a) || a.cable_code.localeCompare(b.cable_code)
    })
    return weighted.slice(0, 8)
  }, [corridor, overview, selectedCode, trace])
  if (!visibleEdges.length) return <EmptyState>没有可显示的物理边</EmptyState>
  return (
    <div className="ft-canvas-wrap">
      <svg className="ft-canvas" viewBox="0 0 820 240" role="img" aria-label="光缆物理拓扑示意">
        {visibleEdges.map((edge, index) => {
          const y = 32 + index * 25
          const selected = edge.cable_code === selectedCode
          const traced = (trace?.members || []).some((item) => item.object_code === edge.cable_code)
          return (
            <g key={edge.edge_id || edge.cable_code} className={selected ? 'selected' : traced ? 'traced' : ''}>
              <line x1="150" y1={y} x2="665" y2={y} />
              <circle cx="150" cy={y} r="4" />
              <circle cx="665" cy={y} r="4" />
              <text x="158" y={y - 6}>{edge.cable_code}</text>
              <text className="node-label" x="10" y={y + 4}>{edge.origin || 'UNKNOWN'}</text>
              <text className="node-label end" x="810" y={y + 4}>{edge.extremity || 'UNKNOWN'}</text>
            </g>
          )
        })}
      </svg>
      {corridor?.members?.length > 1 ? (
        <div className="ft-overlap-note"><Layers3 size={14} /> 同一通道内 {corridor.members.length} 条光缆保持独立显示</div>
      ) : null}
    </div>
  )
}

function FibreMatrix({ matrix, selectedFibre, onSelect }) {
  if (!matrix?.tubes?.length) return <EmptyState>选择光缆后显示束管与纤芯</EmptyState>
  return (
    <div className="ft-matrix-scroll">
      <div className="ft-matrix" role="grid" aria-label={`${matrix.cable_code} 纤芯矩阵`}>
        <div className="ft-matrix-corner">纤位</div>
        {Array.from({ length: 12 }, (_, index) => <div className="ft-matrix-head" key={index}>{index + 1}</div>)}
        {matrix.tubes.map((tube) => (
          <div className="ft-matrix-row" key={tube.tube_no}>
            <div className="ft-tube-label">管 {tube.tube_no}</div>
            {tube.fibres.map((fibre) => {
              const state = fibreCellState(fibre)
              return (
                <button
                  type="button"
                  key={fibre.fibre_id}
                  className={`ft-fibre-cell ${state.tone} ${selectedFibre === fibre.fibre_id ? 'selected' : ''}`}
                  title={`${fibre.fibre_id} · ${state.label}`}
                  aria-label={`${fibre.fibre_id} ${state.label}`}
                  aria-pressed={selectedFibre === fibre.fibre_id}
                  onClick={() => onSelect(fibre.fibre_id)}
                >
                  {fibre.global_no ?? fibre.fibre_no}
                </button>
              )
            })}
          </div>
        ))}
      </div>
    </div>
  )
}

function CapacityLedger({ summary }) {
  const buckets = capacityBuckets(summary)
  const metrics = [
    ['容量', buckets.capacity],
    ['GIS 已用', buckets.used],
    ['明确可用', buckets.availableConfirmed],
    ['未知', buckets.unknown],
  ]
  return (
    <section className="ft-capacity">
      <header><b>容量账本</b><span>{buckets.capacity ? `${buckets.capacity} 芯` : '容量未知'}</span></header>
      <div className="ft-capacity-metrics">
        {metrics.map(([label, value]) => <div key={label}><small>{label}</small><strong>{value ?? '未知'}</strong></div>)}
      </div>
      <p>“明确可用”只来自逐芯确认；不会用“容量－已用”反推。</p>
    </section>
  )
}

function InspectorTab({ activeTab, details, fibreDetails, trace, quality }) {
  if (!details) return <EmptyState>选择光缆或设备查看详情</EmptyState>
  if (activeTab === 'route') {
    return trace?.members?.length ? (
      <ol className="ft-route-list">
        {trace.members.map((item, index) => <li key={`${item.member_id}-${index}`}><span>{index + 1}</span><div><b>{item.object_code}</b><small>{item.member_kind}</small></div></li>)}
      </ol>
    ) : <EmptyState>选择一个纤芯后显示逐跳光路</EmptyState>
  }
  if (activeTab === 'evidence') {
    const evidence = fibreDetails?.evidence?.length ? fibreDetails.evidence : details.evidence
    return evidence?.length ? (
      <div className="ft-evidence-list">
        {fibreDetails ? <p className="ft-evidence-scope">当前纤芯：{fibreDetails.object_code}</p> : null}
        {evidence.map((item) => (
          <article key={item.evidence_id}>
            <FileSearch size={15} />
            <div><b>{item.source_kind}</b><p>{item.sheet_name || 'GIS'} · {item.cell_range || item.field_name || '文件级证据'}</p><small>{item.source_file?.split(/[\\/]/).pop()}</small></div>
          </article>
        ))}
      </div>
    ) : <EmptyState>这个对象暂没有直接证据记录</EmptyState>
  }
  if (activeTab === 'issues') {
    const objectIssues = details.issues || []
    return objectIssues.length ? (
      <div className="ft-issue-list">{objectIssues.map((item) => <article key={item.issue_id}><AlertTriangle size={15} /><div><b>{item.code}</b><p>{item.message}</p></div></article>)}</div>
    ) : <EmptyState>当前对象无质量问题；全网共 {quality.length} 条记录</EmptyState>
  }
  return (
    <dl className="ft-details-list">
      {Object.entries(details.attributes || {}).map(([key, value]) => (
        <div key={key}><dt>{key}</dt><dd>{value ?? '未知'}</dd></div>
      ))}
      {details.splice_summary ? <><div><dt>GIS NB_SPLICES</dt><dd>{details.splice_summary.source_value ?? '未知'}</dd></div><div><dt>关系表计算值</dt><dd>{details.splice_summary.derived_value}</dd></div><div><dt>差异</dt><dd>{details.splice_summary.difference ?? '未知'}</dd></div></> : null}
    </dl>
  )
}

export default function FibreTopologyWorkbench() {
  const { jobId } = useParams()
  const [pm, setPm] = useState('')
  const [pmOptions, setPmOptions] = useState([])
  const [overview, setOverview] = useState(null)
  const [quality, setQuality] = useState([])
  const [queryText, setQueryText] = useState('')
  const deferredQuery = useDeferredValue(queryText)
  const [hits, setHits] = useState([])
  const [selectedCode, setSelectedCode] = useState(null)
  const [details, setDetails] = useState(null)
  const [matrix, setMatrix] = useState(null)
  const [corridor, setCorridor] = useState(null)
  const [selectedFibre, setSelectedFibre] = useState(null)
  const [fibreDetails, setFibreDetails] = useState(null)
  const [trace, setTrace] = useState(null)
  const [activeTab, setActiveTab] = useState('details')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [refreshKey, setRefreshKey] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    Promise.all([
      getTopologyOverview(jobId, { pm: pm || undefined, signal: controller.signal }),
      getTopologyQuality(jobId, { signal: controller.signal }),
    ]).then(([nextOverview, nextQuality]) => {
      setError('')
      setOverview(nextOverview)
      setQuality(nextQuality)
      if (!pm) setPmOptions(nextOverview.pm_nodes || [])
      const codes = new Set(nextOverview.edges.map((edge) => edge.cable_code))
      setSelectedCode((current) => codes.has(current) ? current : nextOverview.edges.find((edge) => edge.cable_code.includes('1006'))?.cable_code || nextOverview.edges[0]?.cable_code || null)
    }).catch((reason) => {
      if (reason.name !== 'AbortError') setError(reason.message)
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false)
    })
    return () => controller.abort()
  }, [jobId, pm, refreshKey])

  useEffect(() => {
    if (!deferredQuery.trim()) return undefined
    const controller = new AbortController()
    searchTopology(jobId, deferredQuery, { signal: controller.signal })
      .then(setHits)
      .catch((reason) => { if (reason.name !== 'AbortError') setError(reason.message) })
    return () => controller.abort()
  }, [deferredQuery, jobId])

  useEffect(() => {
    if (!selectedCode || !overview) return undefined
    const controller = new AbortController()
    const isCable = overview.edges.some((edge) => edge.cable_code === selectedCode)
    const requests = [getTopologyObject(jobId, selectedCode, { signal: controller.signal })]
    if (isCable) requests.push(getFibreMatrix(jobId, selectedCode, { signal: controller.signal }), getTopologyCorridor(jobId, selectedCode, { signal: controller.signal }))
    Promise.all(requests).then(([nextDetails, nextMatrix, nextCorridor]) => {
      setDetails(nextDetails)
      setMatrix(nextMatrix || null)
      setCorridor(nextCorridor || null)
      setSelectedFibre(null)
      setFibreDetails(null)
      setTrace(null)
    }).catch((reason) => { if (reason.name !== 'AbortError') setError(reason.message) })
    return () => controller.abort()
  }, [jobId, overview, selectedCode])

  useEffect(() => {
    if (!selectedFibre) return undefined
    const controller = new AbortController()
    Promise.all([
      traceFibre(jobId, selectedFibre, { direction: 'BOTH', signal: controller.signal }),
      getTopologyObject(jobId, selectedFibre, { signal: controller.signal }),
    ])
      .then(([result, nextFibreDetails]) => { setTrace(result); setFibreDetails(nextFibreDetails); setActiveTab('route') })
      .catch((reason) => { if (reason.name !== 'AbortError') setError(reason.message) })
    return () => controller.abort()
  }, [jobId, selectedFibre])

  const visibleHits = queryText.trim() ? hits : []
  const capacity = details?.capacity || null

  return (
    <main className="ft-workbench">
      <header className="ft-appbar">
        <div className="ft-title"><Network size={24} /><div><h1>光纤拓扑工作台</h1><p>任务 {jobId}</p></div></div>
        <Link to={`/result/${encodeURIComponent(jobId)}`}><ArrowLeft size={15} /> 返回交付结果</Link>
      </header>
      <div className="ft-toolbar">
        <label><span>PM 选择</span><select value={pm} onChange={(event) => { setLoading(true); setPm(event.target.value) }}><option value="">全部 PM</option>{pmOptions.map((item) => <option value={item.code} key={item.code}>{item.code}</option>)}</select></label>
        <label className="ft-search"><Search size={16} /><input value={queryText} onChange={(event) => setQueryText(event.target.value)} placeholder="搜索光缆或设备" /></label>
        <button type="button" onClick={() => { setLoading(true); setRefreshKey((value) => value + 1) }} disabled={loading}><RefreshCw size={15} className={loading ? 'spinning' : ''} /> 刷新</button>
      </div>

      {error ? <div className="ft-error" role="alert"><AlertTriangle size={16} /><div><b>拓扑数据暂时不可用</b><span>{error}</span></div></div> : null}
      <div className="ft-layout">
        <aside className="ft-left-panel">
          <div className="ft-panel-head"><div><Network size={16} /><b>物理拓扑树</b></div><span>{overview?.edges?.length || 0} 条光缆</span></div>
          {visibleHits.length ? <div className="ft-search-results">{visibleHits.map((item) => <button type="button" key={`${item.object_kind}-${item.object_code}`} onClick={() => { setSelectedCode(item.object_code); setQueryText('') }}><span>{item.object_code}</span><small>{item.object_kind}</small></button>)}</div> : null}
          {overview ? <TopologyTree overview={overview} selectedCode={selectedCode} onSelect={setSelectedCode} /> : <EmptyState>{loading ? '正在读取拓扑…' : '没有拓扑数据'}</EmptyState>}
          {corridor?.members?.length > 1 ? <div className="ft-corridor-warning"><Layers3 size={17} /><div><b>存在重合光缆段</b><p>{corridor.members.map((item) => item.cable_code).join('、')}</p><small>仅按显示展开，业务边不会合并。</small></div></div> : null}
        </aside>

        <section className="ft-center-panel">
          <article className="ft-canvas-panel">
            <div className="ft-panel-head"><div><RouteIcon size={16} /><b>光纤拓扑视图</b></div><span>{selectedCode || '未选择'}</span></div>
            <TopologyCanvas overview={overview} corridor={corridor} selectedCode={selectedCode} trace={trace} />
          </article>
          <article className="ft-matrix-panel">
            <div className="ft-panel-head"><div><Database size={16} /><b>束管—纤芯矩阵</b></div><span>{matrix ? `${matrix.cable_code} · ${matrix.capacity ?? '未知'} 芯` : '未选择光缆'}</span></div>
            <FibreMatrix matrix={matrix} selectedFibre={selectedFibre} onSelect={setSelectedFibre} />
            <div className="ft-legend">{[['used','在用'],['available','明确可用'],['reserved','预留'],['connected','连接占用'],['unknown','未知'],['conflict','冲突']].map(([tone,label]) => <span key={tone}><i className={tone} />{label}</span>)}</div>
          </article>
        </section>

        <aside className="ft-inspector">
          <div className="ft-panel-head"><div><Cable size={16} /><b>对象检查器</b></div><span>{details?.object_kind || '—'}</span></div>
          <section className="ft-object-title"><small>当前对象</small><h2>{details?.object_code || '请选择对象'}</h2><p>{overview?.selected_pm || '全网视图'} · 只读证据视图</p></section>
          {capacity ? <CapacityLedger summary={capacity} /> : null}
          <nav className="ft-tabs" aria-label="对象详情页签">{TABS.map(([id,label]) => <button type="button" key={id} className={activeTab === id ? 'active' : ''} onClick={() => setActiveTab(id)}>{label}{id === 'issues' && details?.issues?.length ? <em>{details.issues.length}</em> : null}</button>)}</nav>
          <div className="ft-tab-body"><InspectorTab activeTab={activeTab} details={details} fibreDetails={fibreDetails} trace={trace} quality={quality} /></div>
          {quality.length ? <section className="ft-quality-summary"><AlertTriangle size={17} /><div><b>全网质量提示</b><p>{quality.length} 条记录待解释或复核；未知状态不会进入智能设计。</p></div></section> : null}
        </aside>
      </div>
    </main>
  )
}

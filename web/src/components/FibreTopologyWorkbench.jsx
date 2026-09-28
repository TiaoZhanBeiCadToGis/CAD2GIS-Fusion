import { useDeferredValue, useEffect, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import {
  AlertTriangle,
  ArrowLeft,
  Cable,
  ChevronRight,
  Copy,
  Database,
  Download,
  FileSearch,
  Focus,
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
  getTopologySegments,
  fileUrl,
  searchTopology,
  traceFibre,
} from '../api'
import {
  buildTopologyHierarchy,
  capacityLedgerGroups,
  fibreCellState,
  focusedTopologyEdges,
  issueBlocksDesign,
} from '../fibreTopology'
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
  const roots = useMemo(() => buildTopologyHierarchy(overview, overview.selected_pm), [overview])

  function renderNode(node, depth = 0) {
    return (
      <div className="ft-hierarchy-node" key={`${node.code}-${depth}`} style={{ '--ft-depth': depth }}>
        <button type="button" className={selectedCode === node.code ? 'selected device' : 'device'} onClick={() => onSelect(node.code)}>
          <Network size={14} />
          <span><b>{node.code}</b><small>{node.kind}</small></span>
        </button>
        {node.children.map((branch) => (
          <div className="ft-hierarchy-branch" key={branch.edgeId}>
            <button type="button" aria-selected={selectedCode === branch.cableCode} className={selectedCode === branch.cableCode ? 'selected cable' : 'cable'} onClick={() => onSelect(branch.cableCode)}>
              <Cable size={14} />
              <span><b>{branch.cableCode}</b><small>{node.code} → {branch.node.code}</small></span>
              <ChevronRight size={13} />
            </button>
            {renderNode(branch.node, depth + 1)}
          </div>
        ))}
      </div>
    )
  }

  return (
    <div className="ft-tree" role="tree" aria-label="物理拓扑树">
      {roots.map((node) => renderNode(node))}
    </div>
  )
}

function TopologyCanvas({ overview, selectedCode, selectedSegment, trace }) {
  const visibleEdges = useMemo(() => {
    const corridorCodes = new Set((selectedSegment?.members || []).map((item) => item.cable_code))
    const traceCodes = new Set((trace?.members || []).map((item) => item.object_code))
    const focused = focusedTopologyEdges(overview?.edges || [], selectedCode, 1)
    return focused.sort((a, b) => {
      const score = (edge) => (edge.cable_code === selectedCode ? 3 : corridorCodes.has(edge.cable_code) ? 2 : traceCodes.has(edge.cable_code) ? 1 : 0)
      return score(b) - score(a) || a.cable_code.localeCompare(b.cable_code)
    })
  }, [overview, selectedCode, selectedSegment, trace])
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
      {selectedSegment?.members?.length > 1 ? (
        <div className="ft-overlap-note"><Layers3 size={14} /> 当前局部区段有 {selectedSegment.members.length} 条光缆重合，业务边仍保持独立</div>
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

function CapacityLedger({ ledger }) {
  const groups = capacityLedgerGroups(ledger)
  if (!groups.length) return <section className="ft-capacity"><p>当前拓扑包没有双容量账；需重新构建后才能用于设计判断。</p></section>
  return (
    <section className="ft-capacity">
      <header><b>双容量账</b><span>{ledger.capacity ? `${ledger.capacity} 芯` : '容量未知'}</span></header>
      {groups.map((group) => (
        <div className="ft-ledger-group" key={group.key}>
          <div className="ft-ledger-title"><b>{group.title}</b><small>覆盖率 {group.coverage == null ? '未知' : `${Math.round(group.coverage * 100)}%`}</small></div>
          <div className="ft-capacity-metrics">
            {group.rows.map((row) => <div className={row.key === 'unknown' ? 'unknown' : ''} key={row.key}><small>{row.label}</small><strong>{row.value ?? '未知'}</strong></div>)}
          </div>
        </div>
      ))}
      <p>业务使用与物理连接分别守恒；“通过/熔接”不等于“在用”，“未知”也不等于可用。</p>
    </section>
  )
}

function safeEvidenceDownload(jobId, sourceFile) {
  if (!sourceFile || /^[a-z]:[\\/]/i.test(sourceFile) || sourceFile.startsWith('/') || sourceFile.split(/[\\/]/).includes('..')) return null
  return fileUrl(jobId, sourceFile.replaceAll('\\', '/'))
}

function EvidenceList({ evidence, objectCode, jobId }) {
  if (!evidence?.length) return <EmptyState>这个对象暂没有直接证据记录</EmptyState>
  const copyReference = (item) => {
    const value = [item.source_file, item.sheet_name, item.cell_range || item.field_name].filter(Boolean).join(' · ')
    navigator.clipboard?.writeText(value)
  }
  return (
    <div className="ft-evidence-list">
      {objectCode ? <p className="ft-evidence-scope">当前对象：{objectCode}</p> : null}
      {evidence.map((item) => {
        const href = safeEvidenceDownload(jobId, item.source_file)
        return (
          <article key={item.evidence_id}>
            <FileSearch size={15} />
            <div><b>{item.source_kind}</b><p>{item.sheet_name || 'GIS'} · {item.cell_range || item.field_name || '文件级证据'}</p><small>{item.source_file?.split(/[\\/]/).pop()}</small></div>
            <div className="ft-evidence-actions">
              <button type="button" title="复制证据引用" aria-label="复制证据引用" onClick={() => copyReference(item)}><Copy size={13} /></button>
              {href
                ? <a href={href} download title="从任务目录下载证据" aria-label="下载证据"><Download size={13} /></a>
                : <button type="button" disabled title="外部源文件不允许通过网站直接下载" aria-label="外部证据禁止直接下载"><Download size={13} /></button>}
            </div>
          </article>
        )
      })}
    </div>
  )
}

function IssueQueue({ issues, catalog, filters, onFilters, onSelect }) {
  const codes = [...new Set(catalog.map((item) => item.code))].sort()
  const kinds = [...new Set(catalog.map((item) => item.object_kind))].sort()
  return (
    <div className="ft-issue-queue">
      <div className="ft-issue-filters">
        <select aria-label="问题严重程度" value={filters.severity} onChange={(event) => onFilters({ ...filters, severity: event.target.value })}><option value="">全部级别</option><option value="ERROR">错误</option><option value="WARNING">警告</option><option value="INFO">提示</option></select>
        <select aria-label="问题对象类型" value={filters.objectKind} onChange={(event) => onFilters({ ...filters, objectKind: event.target.value })}><option value="">全部对象</option>{kinds.map((kind) => <option key={kind} value={kind}>{kind}</option>)}</select>
        <select aria-label="问题代码" value={filters.code} onChange={(event) => onFilters({ ...filters, code: event.target.value })}><option value="">全部问题</option>{codes.map((code) => <option key={code} value={code}>{code}</option>)}</select>
        <label><input type="checkbox" checked={filters.blocksDesign} onChange={(event) => onFilters({ ...filters, blocksDesign: event.target.checked })} />只看阻断设计</label>
      </div>
      {issues.length ? <div className="ft-issue-list">{issues.map((item) => <button type="button" key={item.issue_id} onClick={() => onSelect(item.object_id)}><AlertTriangle size={15} /><div><b>{item.code}{issueBlocksDesign(item) ? ' · 阻断设计' : ''}</b><p>{item.object_id} · {item.message}</p></div></button>)}</div> : <EmptyState>当前过滤条件下没有质量问题</EmptyState>}
    </div>
  )
}

function InspectorTab({ activeTab, details, fibreDetails, trace, quality, qualityCatalog, issueFilters, onIssueFilters, onSelect, jobId }) {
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
    return <EvidenceList evidence={evidence} objectCode={fibreDetails?.object_code || details.object_code} jobId={jobId} />
  }
  if (activeTab === 'issues') {
    return <IssueQueue issues={quality} catalog={qualityCatalog} filters={issueFilters} onFilters={onIssueFilters} onSelect={onSelect} />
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
  const [qualityCatalog, setQualityCatalog] = useState([])
  const [issueFilters, setIssueFilters] = useState({ severity: '', code: '', objectKind: '', blocksDesign: false })
  const [queryText, setQueryText] = useState('')
  const deferredQuery = useDeferredValue(queryText)
  const [hits, setHits] = useState([])
  const [selectedCode, setSelectedCode] = useState(null)
  const [details, setDetails] = useState(null)
  const [matrix, setMatrix] = useState(null)
  const [corridor, setCorridor] = useState(null)
  const [segments, setSegments] = useState([])
  const [selectedSegmentId, setSelectedSegmentId] = useState('')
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
    ]).then(([nextOverview, nextQualityCatalog]) => {
      setError('')
      setOverview(nextOverview)
      setQualityCatalog(nextQualityCatalog)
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
    const controller = new AbortController()
    getTopologyQuality(jobId, {
      signal: controller.signal,
      severity: issueFilters.severity || undefined,
      code: issueFilters.code || undefined,
      objectKind: issueFilters.objectKind || undefined,
      pm: pm || undefined,
      blocksDesign: issueFilters.blocksDesign ? true : undefined,
    }).then(setQuality).catch((reason) => {
      if (reason.name !== 'AbortError') setError(reason.message)
    })
    return () => controller.abort()
  }, [issueFilters, jobId, pm, refreshKey])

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
    if (isCable) requests.push(
      getFibreMatrix(jobId, selectedCode, { signal: controller.signal }),
      getTopologyCorridor(jobId, selectedCode, { signal: controller.signal }),
      getTopologySegments(jobId, selectedCode, { signal: controller.signal }),
    )
    Promise.all(requests).then(([nextDetails, nextMatrix, nextCorridor, nextSegments]) => {
      setDetails(nextDetails)
      setMatrix(nextMatrix || null)
      setCorridor(nextCorridor || null)
      setSegments(nextSegments || [])
      setSelectedSegmentId(nextSegments?.[0]?.segment_id || '')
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
  const capacityLedger = details?.capacity_ledger || null
  const selectedSegment = segments.find((segment) => segment.segment_id === selectedSegmentId) || null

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
            <TopologyCanvas overview={overview} selectedCode={selectedCode} selectedSegment={selectedSegment} trace={trace} />
            {segments.length ? <div className="ft-segment-strip" aria-label="局部共路区段">{segments.map((segment, index) => <button type="button" className={segment.segment_id === selectedSegmentId ? 'selected' : ''} key={segment.segment_id} onClick={() => setSelectedSegmentId(segment.segment_id)}><span>区段 {index + 1}</span><b>{segment.length_m.toFixed(3)} m</b><small>{segment.members.length} 条光缆</small></button>)}</div> : <div className="ft-segment-empty"><Focus size={13} />当前光缆没有可确认的重合线段</div>}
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
          {details?.object_kind === 'CABLE' ? <CapacityLedger ledger={capacityLedger} /> : null}
          <nav className="ft-tabs" aria-label="对象详情页签">{TABS.map(([id,label]) => <button type="button" key={id} className={activeTab === id ? 'active' : ''} onClick={() => setActiveTab(id)}>{label}{id === 'issues' && details?.issues?.length ? <em>{details.issues.length}</em> : null}</button>)}</nav>
          <div className="ft-tab-body"><InspectorTab activeTab={activeTab} details={details} fibreDetails={fibreDetails} trace={trace} quality={quality} qualityCatalog={qualityCatalog} issueFilters={issueFilters} onIssueFilters={setIssueFilters} onSelect={(code) => { setSelectedCode(code); setActiveTab('details') }} jobId={jobId} /></div>
          {quality.length ? <section className="ft-quality-summary"><AlertTriangle size={17} /><div><b>全网质量提示</b><p>{quality.length} 条记录待解释或复核；未知状态不会进入智能设计。</p></div></section> : null}
        </aside>
      </div>
    </main>
  )
}

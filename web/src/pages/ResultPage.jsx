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
      if (!response.ok) throw new Error('交付清单暂时无法读取，可从交付文件下载后核对。')
      return response.json()
    }).then(data => setManifestState({ key: manifestKey, data, error: '' })).catch(error => { if (error.name !== 'AbortError') setManifestState({ key: manifestKey, data: null, error: error.message }) })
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
      <SlideDeck className="result-page" ids={slideIds}><AppHeader current={3} minimal /><div className="result-error"><AlertTriangle size={28} /><h1>无法读取任务结果</h1><p>{error}</p><Link to="/">返回入口</Link></div></SlideDeck>
    )
  }

  if (job?.status !== 'completed') return <SlideDeck className="result-page" ids={slideIds}><AppHeader current={3} minimal /><div className="result-error" role="status"><h1>正在读取任务结果…</h1><p>以服务端返回的完成状态为准。</p></div></SlideDeck>

  return (
    <SlideDeck className="result-page" ids={slideIds}>
      <AppHeader current={3} minimal />
      <div className="result-shell">
        <Slide id="result-overview" data-page-screen data-first-screen>
        <div className="result-hero">
          <div>
            <span className="page-kicker">EVIDENCE & DELIVERY</span>
            <h1 className="hero-title"><span className="title-mask"><span className="title-line">转换完成。</span></span><span className="title-mask"><em className="title-line">证据仍在。</em></span></h1>
            <p data-hero-reveal>业务数据、原始来源与审计边界已经随同输出。这里展示的是本次任务返回的实际统计，不把自动接受表述为人工准确率。</p>
          </div>
          <div className="completion-seal"><CheckCircle2 size={30} /><span>PIPELINE</span><b>COMPLETE</b><small>{jobId?.slice(-8)}</small></div>
        </div>

        <div className="result-metrics">
          <BorderGlow as="article" data-hero-reveal><Layers3 size={17} /><span>业务要素</span><b>{businessFeatures ?? '—'}</b><small>FORMAL FEATURES</small></BorderGlow>
          <BorderGlow as="article" data-hero-reveal><GitBranch size={17} /><span>网络边 / 节点</span><b>{result.total_network_edges ?? '—'}<i>/</i>{result.total_network_nodes ?? '—'}</b><small>EDGES / NODES</small></BorderGlow>
          <BorderGlow as="article" data-hero-reveal><Gauge size={17} /><span>结构健康度</span><b>{Number.isFinite(score) ? `${(score * 100).toFixed(1)}%` : '—'}</b><small>STRUCTURAL CHECK</small></BorderGlow>
          <BorderGlow as="article" data-hero-reveal><ScanSearch size={17} /><span>源规则直达占比</span><b>{Number.isFinite(ruleShare) ? `${(ruleShare * 100).toFixed(1)}%` : '—'}</b><small>DIRECT SOURCE / DELIVERY</small></BorderGlow>
        </div>
        <BorderGlow as="section" className="model-audit-card" data-hero-reveal>
          <div><span className="page-kicker">{modelAudit?.provider === 'api' ? 'API INTELLIGENCE' : 'LOCAL INTELLIGENCE'}</span><h2>模型贡献，有据可查。</h2>
            <p>源规则直达占比以最终业务要素为分母。派生对象单独审计；低占比不等于剩余对象识别失败，模型复核也不等于人工验证。</p></div>
          {acceptance && <dl><div><dt>源规则接受</dt><dd>{acceptance.source_rule_accepted}</dd></div><div><dt>模型证据核验接受</dt><dd>{acceptance.source_model_verified}</dd></div><div><dt>派生对象 · 独立审计</dt><dd>{acceptance.derived_without_direct_semantic}</dd></div><div><dt>业务要素总数</dt><dd>{acceptance.denominator}</dd></div></dl>}
          {modelAudit?.enabled && <p>已跳过 {modelAudit.skipped_resolved_objects ?? '—'} 个已完成派生对象；建议可在 Spatial review 定位。准确率增益与人工节时：尚未验证。</p>}
          {modelAudit?.enabled && <p>{modelAudit.cache_note || '缓存仅复用相同证据和模型版本；首轮冷缓存不代表模型贡献低。'}</p>}
          {modelAudit?.status === 'no_actionable_candidates' && <p>没有需要模型处理的候选，本次未发出请求。</p>}
          {modelAudit?.enabled ? <p role="status">{modelAudit.model} · 待审建议 {modelAudit.suggestion_groups ?? "—"} 组 · 涉及 {modelAudit.candidate_objects ?? 0} 个对象 · 请求 {modelAudit.api_requests ?? 0} 次（成功 {modelAudit.successful_requests ?? "—"} 次） · 缓存命中 {modelAudit.cache_hits ?? 0} 组 · {modelAudit.wall_seconds ?? '—'} 秒{modelAudit.skipped_budget ? ` · ${modelAudit.skipped_budget} 个对象超出本轮预算` : ''}{modelAudit.failures ? ` · 调用失败 ${modelAudit.failures} 次：${modelAudit.last_error}` : ''}</p> : modelAudit?.status === 'rules_fallback' ? <p role="status">所选模型 {modelAudit.model} 不可用，本次已自动按既有规则完成转换。{modelAudit.provider === 'api' ? '检查 API 地址、密钥与模型权限并测试通过后，可重新转换。' : '安装并检测模型后，可在下次转换中启用。'}</p> : <p>本次未启用辅助模型。启用后，仅通过源属性与几何核验的提议可自动接受；仅未解决源语义与显式复核候选使用模型；已完成派生对象不重复调用。</p>}
        </BorderGlow>

        <PageNext target="delivery-evidence" label="能力与交付证据" />
        </Slide>
        <DeliveryEvidence result={result} manifest={manifest} error={manifestError} nextTarget={outputFiles.includes('audit/review.html') ? 'spatial-review' : 'network-anatomy'} />
        {outputFiles.includes('audit/review.html') && <Slide id="spatial-review" data-page-screen data-motion-scene><SceneHeading>Spatial review</SceneHeading><BorderGlow as="section" className="downloads-card review-map-card" data-scene-card>
          <h2>本次图纸 · 空间定位与证据复核</h2>
          {spatialState && <p role="status">{spatialState.duplicate_spatial_review_exempt ? "本页已审核，后续相同空间证据免重复检查。" : `已保存 ${spatialState.reviewed}/${spatialState.total} 项人工复核。`} 变更对象与工程规则仍需检查。</p>}
          <a href={fileUrl(jobId,'audit/review.html')} target="_blank" rel="noreferrer">在独立窗口打开（可缩放、查属性、标注）</a>
          <iframe data-media-reveal title="本次转换结果地图与质量复核" src={fileUrl(jobId,'audit/review.html')} loading="lazy" />
          <p>上传复核界面导出的人工标注，生成分层核验统计：</p>
          <input aria-label="导入人工标注" type="file" accept=".json" onChange={async event => {if (!event.target.files[0]) return; try{setEvaluation(await evaluateLabels(jobId,event.target.files[0]))}catch(e){setEvaluation({error:e.message})}}} />
          {evaluation && <pre role="status">{JSON.stringify(evaluation,null,2)}</pre>}
        </BorderGlow><PageNext backTarget="delivery-evidence" backLabel="能力与交付证据" target="network-anatomy" label="八层网络分布" /></Slide>}
        <Slide id="network-anatomy" data-page-screen data-motion-scene><SceneHeading>Network anatomy</SceneHeading>
        <div className="result-grid">
          <BorderGlow as="section" className="layer-result-card" data-scene-card>
            <div className="result-card-title"><div><small>DELIVERY STRUCTURE</small><h2>八层网络分布</h2></div><span>8 STANDARD LAYERS</span></div>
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
            <div className="layer-note"><ShieldCheck size={14} /> 空图层保留标准结构，但不会为填满图例而制造业务要素。</div>
          </BorderGlow>

          <BorderGlow as="section" className="audit-card" data-scene-card>
            <div className="result-card-title"><div><small>EVIDENCE BOUNDARY</small><h2>核验摘要</h2></div><span>{health.available === false ? 'UNAVAILABLE' : 'GENERATED'}</span></div>
            <dl>
              <div><dt>源 CAD 图元</dt><dd>{counters.cad_entities_total ?? result.total_primitives ?? '—'}</dd></div>
              <div><dt>保留文字标注</dt><dd>{result.total_annotations ?? counters.annotations ?? '—'}</dd></div>
              <div><dt>待复核要素</dt><dd>{unresolved.review_feature_count ?? result.total_review_features ?? '—'}</dd></div>
              <div><dt>语义复核队列项</dt><dd>{unresolved.review_queue_count ?? counters.review_required ?? '—'}</dd></div>
              <div><dt>校验错误</dt><dd>{counters.validation_errors ?? health.error_analysis?.total_errors ?? '—'}</dd></div>
              <div><dt>源 CRS</dt><dd>{crs.source_epsg ? `EPSG:${crs.source_epsg}` : '未声明'}</dd></div>
              <div><dt>目标 CRS</dt><dd>{crs.target_epsg ? `EPSG:${crs.target_epsg}` : '未转换'}</dd></div>
            </dl>
            <div className="audit-warning"><AlertTriangle size={15} /><p><b>准确性边界</b><span>自动规则和结构检查已经完成；若没有整图人工 Ground Truth，结果仍需专业人员抽检。</span></p></div>
            {reportFile && <a className="report-link" href={fileUrl(jobId, reportFile)} target="_blank" rel="noreferrer">打开完整审计报告 <ArrowRight size={15} /></a>}
          </BorderGlow>
        </div>

        <PageNext backTarget={outputFiles.includes('audit/review.html') ? 'spatial-review' : 'delivery-evidence'} backLabel={outputFiles.includes('audit/review.html') ? '地图与质量复核' : '能力与交付证据'} target="smart-review" label="智能审查" />
        </Slide>
        <Slide id="smart-review" data-page-screen data-motion-scene><SceneHeading>Smart review</SceneHeading>
          <ReviewWorkbench jobId={jobId} />
          <PageNext backTarget="network-anatomy" backLabel="八层网络分布" target="assisted-design" label="AI 智能设计" />
        </Slide>
        <Slide id="assisted-design" data-page-screen data-motion-scene><SceneHeading>AI design studio · 资产复用</SceneHeading>
          <DesignWorkbench jobId={jobId} />
          <PageNext backTarget="smart-review" backLabel="智能审查" target="deliverables" label="交付文件" />
        </Slide>
        <Slide id="deliverables" data-page-screen data-motion-scene><SceneHeading>The deliverables</SceneHeading>
        <BorderGlow as="section" className="downloads-card" data-scene-card>
          <div className="result-card-title"><div><small>OUTPUT ARTIFACTS</small><h2>交付文件</h2></div><span>{outputFiles.length} FILES</span></div>
          <a className="report-link" href={`${API_ROOT}/jobs/${encodeURIComponent(jobId)}/bundle`}>下载完整交付 ZIP（工程、图层、样式、审计）</a>
          <div className={`topology-entry-state ${topologyView.tone}`}>
            <div><Network size={17} /><p><b>{topologyView.label}</b><span>{topologyView.reason}</span></p></div>
            {canOpenTopology(topologyState.status) ? (
              <Link className="report-link" to={`/topology/${encodeURIComponent(jobId)}`}>打开光纤拓扑工作台</Link>
            ) : topologyState.status === 'REGISTERED' || topologyState.status === 'FAILED' || topologyState.status === 'INVALID' ? (
              <button type="button" onClick={requestTopologyBuild} disabled={topologyState.building}>{topologyView.action}</button>
            ) : topologyState.status === 'NOT_CONFIGURED' ? (
              <Link className="report-link" to="/#intake">补充五类拓扑资料</Link>
            ) : null}
            {topologyState.error && <small role="alert">{topologyState.error}</small>}
          </div>
          <div className="qgis-build"><p>QGIS 工程构建：{({ built: '已生成', completed: '已生成', failed: '失败', unavailable: '不可用', skipped: '已跳过' })[result.qgis_build?.status] || result.qgis_build?.status || '未请求'}</p>{(result.qgis_build?.message || result.qgis_build?.reason) && <details><summary>查看构建记录</summary><pre>{result.qgis_build.message || result.qgis_build.reason}</pre></details>}</div>
          <div className="file-list">
            {outputFiles.length ? outputFiles.map((name) => (
              <a href={fileUrl(jobId, name)} key={name} download>
                <span>{fileIcon(name)}</span><p><b>{name.split('/').pop()}</b><small>{name.includes('/') ? name.slice(0, name.lastIndexOf('/')) : 'DELIVERY ROOT'}</small></p><ArrowDownToLine size={16} />
              </a>
            )) : <p className="empty-files">服务没有返回可下载产物。</p>}
          </div>
        </BorderGlow>

        <div className="result-actions">
          <Link className="new-conversion" to="/"><Plus size={16} /> 新建转换</Link>
          <p>任务耗时 {Math.round(job?.elapsed_seconds || 0)} 秒 · {job?.output_format?.toUpperCase()} · {job?.profile?.toUpperCase()}</p>
        </div>
        <PageNext to="/" label="开始下一次转换" backTarget="assisted-design" backLabel="AI 智能设计" />
        </Slide>
      </div>
    </SlideDeck>
  )
}

export default ResultPage

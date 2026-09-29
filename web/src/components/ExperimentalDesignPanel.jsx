import { useEffect, useState } from 'react'
import {
  createExperimentalDraft, fileUrl, generateExperimentalScenario,
  getExperimentalDraftMap, getExperimentalMap, listExperimentalDrafts,
  previewExperimentalDraft,
} from '../api'
import ExperimentalDesignMap from './ExperimentalDesignMap'

const RISK_LABELS = {
  CAPACITY_UNVERIFIED: '端口容量未核实',
  CARRIER_UNVERIFIED: '承载路径未核实',
  CONSTRUCTION_UNVERIFIED: '施工条件未核实',
  SERVICE_RELATION_UNVERIFIED: '服务关系未人工确认',
  SITE_DIRECT_CONCEPT: '直达站点概念线，非入户施工段',
}

export default function ExperimentalDesignPanel({ jobId }) {
  const [scenario, setScenario] = useState(null)
  const [map, setMap] = useState(null)
  const [selectedIds, setSelectedIds] = useState([])
  const [visible, setVisible] = useState(true)
  const [preview, setPreview] = useState(null)
  const [draft, setDraft] = useState(null)
  const [savedDrafts, setSavedDrafts] = useState([])
  const [draftMap, setDraftMap] = useState(null)
  const [viewDraft, setViewDraft] = useState(false)
  const [actor, setActor] = useState('')
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const features = map?.proposals?.features || []
  const availableIds = features.map((feature) => feature.properties.candidate_id)
  const selectedSet = new Set(selectedIds)
  const displayedMap = viewDraft && draftMap ? draftMap : map
  const displayedIds = viewDraft && draftMap
    ? draftMap.proposals.features.map((feature) => feature.properties.candidate_id)
    : selectedIds

  useEffect(() => {
    const controller = new AbortController()
    listExperimentalDrafts(jobId, { signal: controller.signal })
      .then((result) => setSavedDrafts(result.drafts || []))
      .catch((requestError) => {
        if (requestError.name !== 'AbortError' && requestError.status !== 404) setError(requestError.message)
      })
    return () => controller.abort()
  }, [jobId])

  async function openDraft(item) {
    setBusy('open-draft')
    setError('')
    try {
      const loaded = await getExperimentalDraftMap(jobId, item.draft_id)
      setDraft(item)
      setDraftMap(loaded)
      setViewDraft(true)
    } catch (requestError) {
      setError(requestError.message)
    } finally {
      setBusy('')
    }
  }

  async function generate() {
    setBusy('generate')
    setError('')
    setNotice('')
    setPreview(null)
    try {
      const result = await generateExperimentalScenario(jobId)
      const nextScenario = result.generated_experimental_scenario
      const nextMap = await getExperimentalMap(jobId, nextScenario.scenario_id)
      const nextAvailable = new Set(nextMap.proposals.features.map((item) => item.properties.candidate_id))
      setScenario(nextScenario)
      setMap(nextMap)
      setSelectedIds((current) => current.filter((id) => nextAvailable.has(id)))
      setDraft(null)
      setDraftMap(null)
      setViewDraft(false)
      setNotice(`生成 ${nextMap.proposals.features.length} 条实验建议线；不能据此认定住户断网或线路可施工。`)
    } catch (requestError) {
      setError(requestError.message)
    } finally {
      setBusy('')
    }
  }

  function updateSelection(ids) {
    setSelectedIds(ids)
    setPreview(null)
  }

  function toggle(id) {
    updateSelection(selectedSet.has(id)
      ? selectedIds.filter((value) => value !== id)
      : [...selectedIds, id].sort())
  }

  async function preflight() {
    setBusy('preview')
    setError('')
    setNotice('')
    try {
      const result = await previewExperimentalDraft(jobId, {
        scenario_id: scenario.scenario_id, selected_candidate_ids: selectedIds,
      })
      setPreview(result)
    } catch (requestError) {
      setPreview(null)
      setError(requestError.message)
    } finally {
      setBusy('')
    }
  }

  async function commit() {
    if (!preview || !actor.trim() || !reason.trim()) return
    setBusy('commit')
    setError('')
    try {
      const result = await createExperimentalDraft(jobId, {
        scenario_id: scenario.scenario_id,
        selected_candidate_ids: preview.selected_candidate_ids,
        actor: actor.trim(), reason: reason.trim(),
        expected_source_sha256: preview.source_gpkg_sha256,
        expected_revision: preview.revision,
      })
      setDraft(result)
      setSavedDrafts((current) => [...current.filter((item) => item.draft_id !== result.draft_id), result])
      setPreview(null)
      setNotice(`实验草案 ${result.draft_id} 已生成；不代表工程审批。`)
      try {
        const loaded = await getExperimentalDraftMap(jobId, result.draft_id)
        setDraftMap(loaded)
        setViewDraft(true)
      } catch (requestError) {
        setError(`草案已生成，但网页预览未能加载：${requestError.message}`)
      }
    } catch (requestError) {
      setPreview(null)
      if (requestError.code === 'EXPERIMENTAL_REVISION_CONFLICT') {
        try {
          const fresh = await previewExperimentalDraft(jobId, {
            scenario_id: scenario.scenario_id, selected_candidate_ids: selectedIds,
          })
          setNotice(`另一批次已提交，当前修订 ${fresh.revision}。选择已保留，请重新预检并确认。`)
        } catch (refreshError) {
          setError(`修订已变化，刷新失败：${refreshError.message}`)
        }
      } else if (['SOURCE_FACTS_CHANGED', 'STALE_DESIGN_INPUT', 'STALE_SCENARIO'].includes(requestError.code)) {
        try {
          const response = await generateExperimentalScenario(jobId)
          const nextScenario = response.generated_experimental_scenario
          const nextMap = await getExperimentalMap(jobId, nextScenario.scenario_id)
          const matching = new Set(nextMap.proposals.features.map((feature) => feature.properties.candidate_id))
          setScenario(nextScenario)
          setMap(nextMap)
          setSelectedIds((current) => current.filter((id) => matching.has(id)))
          setNotice('已刷新输入与方案，仍可匹配的选择已保留；请重新预检并确认。')
        } catch (refreshError) {
          setNotice('输入数据已变；当前选择暂存，请先重新分析输入，再生成方案。')
          setError(`输入刷新失败：${refreshError.message}`)
        }
      }
      if (!['EXPERIMENTAL_REVISION_CONFLICT', 'SOURCE_FACTS_CHANGED', 'STALE_DESIGN_INPUT', 'STALE_SCENARIO'].includes(requestError.code)) {
        setError(requestError.message)
      }
    } finally {
      setBusy('')
    }
  }

  return <section className="experimental-design-panel" aria-labelledby="experimental-design-title">
    <div className="design-section-title">
      <div><small>EXPERIMENTAL · VISUAL BATCH</small><h3 id="experimental-design-title">可视化批量辅助设计</h3></div>
      <button type="button" onClick={generate} disabled={Boolean(busy)}>{busy === 'generate' ? '生成中…' : scenario ? '重新读取建议线' : '生成实验建议线'}</button>
    </div>
    <p className="experimental-caveat">仅根据当前图纸提出概念线路。未绘制入户线不等于已断网；设计建议不是转换事实、工程可施工结论或正式审批。</p>
    {error && <p className="design-alert" role="alert">{error}</p>}
    {notice && <p className="design-notice" role="status">{notice}</p>}
    {scenario && map && <>
      <div className="experimental-stats"><span>可视建议线 <b>{availableIds.length}</b></span><span>已选 <b>{selectedIds.length}</b></span><span>待补资料 <b>{scenario.metadata?.blocked_premises?.length || 0}</b></span></div>
      <div className="experimental-actions" role="group" aria-label="实验建议线批量操作">
        <button type="button" aria-pressed={visible} onClick={() => setVisible((value) => !value)}>{visible ? '隐藏全部建议线' : '显示全部建议线'}</button>
        <button type="button" disabled={!availableIds.length} onClick={() => updateSelection([...availableIds].sort())}>全选当前方案</button>
        <button type="button" disabled={!selectedIds.length} onClick={() => updateSelection([])}>清空选择</button>
      </div>
    </>}
    {displayedMap && <>
      {viewDraft && <div className="experimental-draft-view-label">
        <b>正在预览实验草案 {displayedMap.draft_id}</b>
        <span>仅显示本草案已选线路与独立保存的原图副本。</span>
        {scenario && map && <button type="button" onClick={() => setViewDraft(false)}>返回全部建议线</button>}
      </div>}
      <ExperimentalDesignMap key={viewDraft ? displayedMap.draft_id : scenario.scenario_id}
        context={displayedMap.context} proposals={displayedMap.proposals} visible={viewDraft ? true : visible}
        selectedIds={displayedIds} onSelectionChange={viewDraft ? undefined : updateSelection}
        spatialStatus={displayedMap.spatial_status} />
    </>}
    {scenario && map && <>
      <details className="experimental-keyboard-list">
        <summary>键盘／屏幕阅读器选择建议线（{selectedIds.length}/{availableIds.length}）</summary>
        <p>可用 Tab 浏览复选框，空格选择；上方也可一键全选或清空。这里是批量草案选择，不是逐条工程审批。</p>
        <ul>{features.map((feature) => {
          const id = feature.properties.candidate_id
          return <li key={id}><label><input type="checkbox" checked={selectedSet.has(id)} onChange={() => toggle(id)} />
            <span>{feature.properties.premise} → {feature.properties.proposed_endpoint}</span>
            <small>{feature.properties.route_basis}</small></label></li>
        })}</ul>
      </details>
      <div className="experimental-submit">
        <button type="button" className="design-primary" disabled={!selectedIds.length || Boolean(busy)} onClick={preflight}>预检所选 {selectedIds.length} 条并生成草案</button>
        <span>可只采纳框选子集；原八图层与正式审批记录保持不变。</span>
      </div>
      {preview && <div className="experimental-confirm" role="dialog" aria-label="确认实验批量草案">
        <h4>确认纳入实验草案：{preview.selected_count} 条</h4>
        <p>来源摘要：{preview.source_gpkg_sha256} · 预检修订 {preview.revision}。本操作不会成为正式 APPROVED。</p>
        <div className="experimental-evidence-list">
          <b>端点依据</b>{Object.entries(preview.endpoint_basis_counts || {}).map(([basis, count]) =>
            <span key={basis}>{basis}：{count}</span>)}
        </div>
        <div className="experimental-risk-list">{Object.entries(preview.risk_counts).map(([flag, count]) =>
          <span key={flag}>{RISK_LABELS[flag] || flag}：{count}</span>)}</div>
        <div className="experimental-blocked-list">
          <b>本次方案仍待补资料：{preview.blocked_premises?.length || 0} 项</b>
          {(preview.blocked_premises || []).map((item, index) =>
            <span key={`${item.premise || 'unknown'}-${index}`}>{item.premise || '未编号对象'} · {item.reason}</span>)}
        </div>
        <div className="experimental-reviewer">
          <label>复核人<input value={actor} onChange={(event) => setActor(event.target.value)} /></label>
          <label>本次采纳依据<input value={reason} onChange={(event) => setReason(event.target.value)} /></label>
        </div>
        <div className="experimental-actions">
          <button type="button" className="design-primary" disabled={Boolean(busy) || !actor.trim() || !reason.trim()} onClick={commit}>确认并生成独立实验草案</button>
          <button type="button" onClick={() => setPreview(null)} disabled={Boolean(busy)}>取消，继续框选</button>
        </div>
      </div>}
    </>}
    {draft && <div className="experimental-draft-result" role="status">
        <b>{draft.draft_id} · EXPERIMENTAL / NOT ENGINEERING APPROVED</b>
        <p>仅包含本次选择的 {draft.selected_count} 条建议线；源转换成品未覆盖。</p>
        <div className="experimental-actions">
          <button type="button" onClick={() => openDraft(draft)} disabled={Boolean(busy)}>在地图中预览草案</button>
          <a href={fileUrl(jobId, `${draft.path}/proposals.geojson`)} target="_blank" rel="noreferrer">下载新版本线路 GeoJSON</a>
          <a href={fileUrl(jobId, `${draft.path}/proposals.gpkg`)} target="_blank" rel="noreferrer">下载建议线 GPKG</a>
          {draft.files?.['proposal.qgz'] && <a href={fileUrl(jobId, `${draft.path}/proposal.qgz`)} target="_blank" rel="noreferrer">下载 QGIS 草案</a>}
          <a href={fileUrl(jobId, `${draft.path}/manifest.json`)} target="_blank" rel="noreferrer">查看版本与审计清单</a>
        </div>
        {draft.qgz_status !== 'CREATED' && <small>QGIS 工程未生成：{draft.qgz_message}</small>}
      </div>}
    {savedDrafts.length > 0 && <div className="experimental-saved-drafts">
      <b>已有实验草案</b>
      {savedDrafts.map((item) => <button type="button" key={item.draft_id}
        onClick={() => openDraft(item)} disabled={Boolean(busy)}>预览 {item.draft_id}</button>)}
    </div>}
  </section>
}

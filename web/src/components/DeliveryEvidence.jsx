import BorderGlow from './BorderGlow'
import SceneHeading from './SceneHeading'
import PageNext from './PageNext'
import { Slide } from './SlideDeck'
const names = {
  address_context: '地址上下文', carrier_network: '承载网络', homepass_area_service: '覆盖区服务',
  legend_codebook: '图例码本', multidimensional_classification: '多维分类', project_participants: '项目参与方',
  rooted_optical_network: '有根光网络', schematic_fibre_allocation: '原理图纤芯分配',
  service_zone_hierarchy: '服务区层级', support_colocation: '设备与支撑共位', terminal_building_service: '终端建筑服务',
}
const statuses = { AVAILABLE: '证据可用', PARTIAL: '部分证据', CONFLICTING: '证据冲突', ABSENT: '未发现证据', UNAVAILABLE: '证据不足', DISABLED: '已禁用', NOT_APPLICABLE: '不适用' }
const strategies = { hybrid: '终端建筑 + 覆盖区', terminal_pbo_building: '终端设备 → 建筑', homepass_fat_area: '分纤设备 → 覆盖区', conservative: '保守推断', none: '未启用服务关系策略' }
const publicationNames = { STAGING: '待复核交付', VALIDATED: '已校验', PUBLISHED: '已发布', REJECTED: '已驳回' }
const familyNames = { building_access: '建筑接入型', homepass_fat: 'Homepass / FAT 型' }
const factNames = { APPLIED: '已加载已审核原图事实', SOURCE_MISMATCH: '源文件已变化，未加载旧项目事实', FAMILY_NOT_ACCEPTED: '图纸族未通过，未加载项目事实', DISABLED: '项目事实已关闭', NOT_REQUESTED: '未加载项目事实' }
const familyStatuses = { MATCHED: '源证据匹配', INSUFFICIENT_EVIDENCE: '族证据不足，使用通用处理', AMBIGUOUS: '制式证据冲突，使用通用处理', REQUESTED_FAMILY_CONFLICT: '所选配置与源证据不符', DISABLED: '图纸族规则已关闭' }

export default function DeliveryEvidence({ result, manifest, error, nextTarget }) {
  const capabilities = manifest?.capabilities || result.capabilities || {}
  const plan = manifest?.strategy_plan || result.strategy_plan || {}
  const publication = manifest?.publication_status || result.publication_status
  const gate = manifest?.quality_gate
  const profile = manifest?.converter?.profile_resolution || result.stats?.profile_resolution
  const sourceRecords = [...Object.values(profile?.source_variables?.variables || {}), ...Object.values(profile?.source_variables?.root_bindings || {})]
  return <Slide id="delivery-evidence" data-page-screen data-second-screen data-motion-scene><SceneHeading>Evidence first</SceneHeading><BorderGlow as="section" className="evidence-card" data-scene-card>
    <div className="result-card-title"><div><small>CAPABILITIES & STRATEGY</small><h2>这张图纸，支持哪些推断？</h2></div><span>{manifest?.contract_version || result.contract_version ? `CONTRACT ${manifest?.contract_version || result.contract_version}` : 'LEGACY RESULT'}</span></div>
    <div className="evidence-summary">
      <p><small>交付状态</small><b>{publicationNames[publication] || publication || '未提供'}</b><span>转换完成与发布审核分别记录</span></p>
      <p><small>服务关系策略</small><b>{strategies[plan.service_strategy] || plan.service_strategy || '未提供'}</b><span>依据图纸证据及依赖条件制定</span></p>
      <p><small>自动质量门禁</small><b>{gate?.passed === true ? '自动检查通过' : gate?.passed === false ? '存在待处理项' : '未提供'}</b><span>不代表人工核验准确率</span></p>
    </div>
    {error && <p className="evidence-note">{error}</p>}
    <details className="profile-resolution" open>
      <summary>本次图纸的规则与项目事实</summary>
      {profile ? <>
        <p>图纸族：<b>{familyNames[profile.selected_family] || profile.selected_family || '未选择'}</b> · {familyStatuses[profile.status] || profile.status}</p>
        <p>项目事实：<b>{factNames[profile.project_facts?.status] || '状态未提供'}</b></p>
        <p>本图源声明：{sourceRecords.filter(item => item.status === 'ACCEPTED').length} 项通过唯一性检查，{sourceRecords.filter(item => item.status === 'CONFLICT').length} 项冲突。模板变量从当前图纸重新读取，缺失值不沿用样例。</p>
        <p>规则按通用核心、图纸族、项目事实依次组合。族匹配不代表整图转换正确；缺失的编号、容量与连接仍需核实。</p>
        <details><summary>查看源证据与加载记录</summary><pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: '20rem', overflow: 'auto' }}>{JSON.stringify(profile, null, 2)}</pre></details>
      </> : <p>旧任务未记录加载依据，重新转换后可查看。</p>}
    </details>
    {Object.keys(capabilities).length ? <div className="capability-grid">{Object.entries(capabilities).map(([key, finding]) => {
      const step = plan.steps?.find(item => item.step_id === key)
      return <BorderGlow as="details" borderRadius={10} glowRadius={14} key={key} className={`capability-item ${finding.status?.toLowerCase()}`}>
        <summary><span>{names[key] || key}<small>{statuses[finding.status] || finding.status || '未知'}</small></span><b>{step?.enabled === true ? '计划启用' : step?.enabled === false ? '未启用' : '查看证据'}<span> +</span></b></summary>
        <div><p>{step?.blocked_by?.length ? `依赖未满足：${step.blocked_by.map(dependency => dependency.split('|').map(name => names[name] || name).join(' 或 ')).join('、')}` : '状态来自本次交付清单。计划启用不等于人工确认。'}</p><p>原因代码：{(step?.reason_codes || finding.reason_codes || []).join(' · ') || '未提供'}</p><p>证据引用：{finding.evidence_refs?.length ?? 0} 条</p><code>{(finding.evidence_refs || []).slice(0, 5).join('\n') || '无可展示引用'}</code></div>
      </BorderGlow>
    })}</div> : <p className="evidence-note">此任务未提供能力与策略明细。重新转换后可生成最新交付清单。</p>}
    <p className="evidence-note">推断默认值应连同来源与待复核标记查看；完整字段证据请在地图属性、GIS 字段或字段填充报告中核对。</p>
  </BorderGlow><PageNext backTarget="result-overview" backLabel="结果概览" target={nextTarget} label={nextTarget === 'spatial-review' ? '地图与质量复核' : '八层网络分布'} /></Slide>
}

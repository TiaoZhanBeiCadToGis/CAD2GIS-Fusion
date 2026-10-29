import BorderGlow from './BorderGlow'
import SceneHeading from './SceneHeading'
import PageNext from './PageNext'
import { Slide } from './SlideDeck'
const names = {
  address_context: 'Address context', carrier_network: 'Carrier network', homepass_area_service: 'Coverage-area service',
  legend_codebook: 'Legend codebook', multidimensional_classification: 'Multi-dimensional classification', project_participants: 'Project participants',
  rooted_optical_network: 'Rooted optical network', schematic_fibre_allocation: 'Schematic fibre allocation',
  service_zone_hierarchy: 'Service-zone hierarchy', support_colocation: 'Equipment and support co-location', terminal_building_service: 'Terminal-to-building service',
}
const statuses = { AVAILABLE: 'Evidence available', PARTIAL: 'Partial evidence', CONFLICTING: 'Conflicting evidence', ABSENT: 'No evidence found', UNAVAILABLE: 'Insufficient evidence', DISABLED: 'Disabled', NOT_APPLICABLE: 'Not applicable' }
const strategies = { hybrid: 'Terminal buildings + Coverage areas', terminal_pbo_building: 'Terminal devices → Buildings', homepass_fat_area: 'Distribution devices → Coverage areas', conservative: 'Conservative inference', none: 'No service-relation strategy' }
const publicationNames = { STAGING: 'Staged for review', VALIDATED: 'Validated', PUBLISHED: 'Published', REJECTED: 'Rejected' }
const familyNames = { building_access: 'Building access', homepass_fat: 'Homepass / FAT' }
const factNames = { APPLIED: 'Reviewed source facts loaded', SOURCE_MISMATCH: 'Source changed; previous project facts not loaded', FAMILY_NOT_ACCEPTED: 'Drawing family not accepted; project facts not loaded', DISABLED: 'Project facts disabled', NOT_REQUESTED: 'Project facts not loaded' }
const familyStatuses = { MATCHED: 'Source evidence matched', INSUFFICIENT_EVIDENCE: 'Insufficient family evidence; using general processing', AMBIGUOUS: 'Conflicting family evidence; using general processing', REQUESTED_FAMILY_CONFLICT: 'Selected profile conflicts with source evidence', DISABLED: 'Drawing-family rules disabled' }

export default function DeliveryEvidence({ result, manifest, error, nextTarget, artifactUrl }) {
  const capabilities = manifest?.capabilities || result.capabilities || {}
  const plan = manifest?.strategy_plan || result.strategy_plan || {}
  const publication = manifest?.publication_status || result.publication_status
  const gate = manifest?.quality_gate
  const profile = manifest?.converter?.profile_resolution || result.stats?.profile_resolution
  const sourceRecords = [...Object.values(profile?.source_variables?.variables || {}), ...Object.values(profile?.source_variables?.root_bindings || {})]
  return <Slide id="delivery-evidence" data-page-screen data-second-screen data-motion-scene><SceneHeading>Evidence first</SceneHeading><BorderGlow as="section" className="evidence-card" data-scene-card>
    <div className="result-card-title"><div><small>CAPABILITIES & STRATEGY</small><h2>What does this drawing support?</h2></div><span>{manifest?.contract_version || result.contract_version ? `CONTRACT ${manifest?.contract_version || result.contract_version}` : 'LEGACY RESULT'}</span></div>
    <div className="evidence-summary">
      <p><small>Delivery status</small><b>{publicationNames[publication] || publication || 'Not provided'}</b><span>Conversion and release review are recorded separately</span></p>
      <p><small>Service-relation strategy</small><b>{strategies[plan.service_strategy] || plan.service_strategy || 'Not provided'}</b><span>Based on source evidence and dependencies</span></p>
      <p><small>Automated quality gate</small><b>{gate?.passed === true ? 'Automated checks passed' : gate?.passed === false ? 'Action required' : 'Not provided'}</b><span>Separate from human-validated accuracy</span></p>
    </div>
    {error && <p className="evidence-note">{error}</p>}
    {manifest?.workflow && <details className="profile-resolution" open>
      <summary>Source to QGIS handover</summary>
      <p>Follow the source binding, stage evidence, registration review, SVG catalog and QGIS package in order. Pending checks stay visible.</p>
      <ol>{(manifest.workflow.stages || []).map(stage => <li key={stage.id}>
        <b>{stage.title}</b> — {stage.status}
        <p>{stage.artifacts.map(item => artifactUrl ? <a key={item.key} href={artifactUrl(item.path)} target="_blank" rel="noreferrer" style={{ marginRight: '1rem' }}>{item.key}</a> : <span key={item.key}>{item.path} </span>)}</p>
      </li>)}</ol>
      {artifactUrl && <a href={artifactUrl('workflow.html')} target="_blank" rel="noreferrer">Open portable workflow and instructions</a>}
    </details>}
    <details className="profile-resolution" open>
      <summary>Rules and project facts for this drawing</summary>
      {profile ? <>
        <p>Drawing family: <b>{familyNames[profile.selected_family] || profile.selected_family || 'Not selected'}</b> / {familyStatuses[profile.status] || profile.status}</p>
        <p>Project facts: <b>{factNames[profile.project_facts?.status] || 'Status not provided'}</b></p>
        <p>Source declarations: {sourceRecords.filter(item => item.status === 'ACCEPTED').length} passed uniqueness checks; {sourceRecords.filter(item => item.status === 'CONFLICT').length} conflict. Template variables are read from this drawing; missing values are not copied from examples.</p>
        <p>Rules combine the general core, drawing family and project facts. Family matching does not validate the full drawing; missing codes, capacities and connections still require review.</p>
        <details><summary>View source evidence and loading records</summary><pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: '20rem', overflow: 'auto' }}>{JSON.stringify(profile, null, 2)}</pre></details>
      </> : <p>This older job has no loading record. Convert it again to capture one.</p>}
    </details>
    {Object.keys(capabilities).length ? <div className="capability-grid">{Object.entries(capabilities).map(([key, finding]) => {
      const step = plan.steps?.find(item => item.step_id === key)
      return <BorderGlow as="details" borderRadius={10} glowRadius={14} key={key} className={`capability-item ${finding.status?.toLowerCase()}`}>
        <summary><span>{names[key] || key}<small>{statuses[finding.status] || finding.status || 'Unknown'}</small></span><b>{step?.enabled === true ? 'Planned' : step?.enabled === false ? 'Not enabled' : 'View evidence'}<span> +</span></b></summary>
        <div><p>{step?.blocked_by?.length ? `Missing dependencies: ${step.blocked_by.map(dependency => dependency.split('|').map(name => names[name] || name).join(' or ')).join(', ')}` : 'Status comes from this delivery manifest. Planned steps still require applicable review.'}</p><p>Reason codes: {(step?.reason_codes || finding.reason_codes || []).join(' / ') || 'Not provided'}</p><p>Evidence references: {finding.evidence_refs?.length ?? 0} records</p><code>{(finding.evidence_refs || []).slice(0, 5).join('\n') || 'No references to display'}</code></div>
      </BorderGlow>
    })}</div> : <p className="evidence-note">This job has no capability or strategy details. Convert it again to create a current manifest.</p>}
    <p className="evidence-note">Inspect inferred defaults with their sources and review flags. Full field evidence is available in map attributes, GIS fields and field-population reports.</p>
  </BorderGlow><PageNext backTarget="result-overview" backLabel="Result overview" target={nextTarget} label={nextTarget === 'spatial-review' ? 'Map and quality review' : 'Eight-layer network'} /></Slide>
}

import { useMemo, useState } from 'react'
import { CheckCircle2, FileArchive, Network, Play, UploadCloud } from 'lucide-react'
import { Link } from 'react-router-dom'
import { buildTopology, createTopologyProject } from '../api'
import {
  canOpenTopology,
  TOPOLOGY_FILE_ROLES,
  topologyStatusPresentation,
  validateTopologySelection,
} from '../topologyProject'
import './TopologyProjectWizard.css'

const evidenceDescriptions = {gis:'空间对象与光缆几何',routes_optiques:'纤芯业务状态与光路',plans_de_boite:'箱体熔接与直通关系',plan_de_baie:'机架、托盘与端接记录',synoptique:'设备及骨干光缆连接'}


function fileSize(file) {
  if (!file) return ''
  if (file.size < 1_000_000) return `${Math.max(1, Math.round(file.size / 1000))} KB`
  return `${(file.size / 1_000_000).toFixed(1)} MB`
}


export default function TopologyProjectWizard() {
  const [projectCode, setProjectCode] = useState('')
  const [files, setFiles] = useState({})
  const [touched, setTouched] = useState(false)
  const [phase, setPhase] = useState('selecting')
  const [jobId, setJobId] = useState('')
  const [status, setStatus] = useState('NOT_CONFIGURED')
  const [message, setMessage] = useState('')
  const validation = useMemo(() => validateTopologySelection(files), [files])
  const statusView = topologyStatusPresentation(status)
  const readyToRegister = validation.valid && projectCode.trim() && phase === 'selecting'

  const selectFile = (role, file) => {
    setTouched(true)
    setFiles((current) => ({ ...current, [role]: file || undefined }))
  }

  const register = async () => {
    setTouched(true)
    if (!readyToRegister) return
    setPhase('uploading')
    setMessage('Uploading and checking five evidence sources…')
    try {
      const job = await createTopologyProject({ projectCode: projectCode.trim(), files })
      setJobId(job.job_id)
      setStatus(job.topology_status || 'REGISTERED')
      setPhase('registered')
      setMessage('Evidence is saved by role. Build the topology next to query the network.')
    } catch (error) {
      setPhase('selecting')
      setMessage(error.message)
    }
  }

  const build = async () => {
    if (!jobId) return
    setStatus('BUILDING')
    setPhase('building')
    setMessage('Linking spatial objects, cables, tubes, fibres, splices and terminations…')
    try {
      await buildTopology(jobId)
      setStatus('READY')
      setPhase('ready')
      setMessage('Topology built. Unknown values remain unknown and are excluded from available capacity.')
    } catch (error) {
      setStatus('FAILED')
      setPhase('registered')
      setMessage(error.message)
    }
  }

  return (
    <section className="topology-project-wizard" aria-labelledby="topology-project-title">
      <div className="topology-wizard-heading">
        <div><small>FIBRE EVIDENCE PROJECT</small><h3 id="topology-project-title">Build fibre network topology</h3></div>
        <Network size={24} aria-hidden="true" />
      </div>
      <p>适用于已有 GIS 与竣工记录的工程。五类资料分别说明空间对象、光路、熔接、端接与骨干连接关系。</p>

      <label className="topology-project-code">
        <span>Project code</span>
        <input value={projectCode} onChange={(event) => setProjectCode(event.target.value)} placeholder="For example, EJA01-MRJ01" disabled={phase !== 'selecting'} />
        {touched && !projectCode.trim() && <small>填写项目编码，便于后续追踪这组工程资料。</small>}
      </label>

      <div className="topology-role-grid">
        {TOPOLOGY_FILE_ROLES.map((role) => {
          const file = files[role.key]
          const error = touched ? validation.errors[role.key] : ''
          return (
            <label className={`topology-role ${file ? 'has-file' : ''} ${error ? 'has-error' : ''}`} key={role.key}>
              <input
                type="file"
                accept={role.accept}
                disabled={phase !== 'selecting'}
                onChange={(event) => selectFile(role.key, event.target.files?.[0])}
              />
              <FileArchive size={18} aria-hidden="true" />
              <span className="topology-role-copy">
                <b>{role.label}</b>
                <small>{file ? `${file.name} / ${fileSize(file)}` : `${evidenceDescriptions[role.key]} / ${role.format}`}</small>
                {error && <em>{error}</em>}
              </span>
              {file ? <CheckCircle2 size={18} aria-label="Selected" /> : <UploadCloud size={18} aria-label="Choose file" />}
            </label>
          )
        })}
      </div>

      {jobId && (
        <div className={`topology-build-state ${statusView.tone}`} role="status">
          <span><i />{statusView.label}</span>
          <p>{statusView.reason}</p>
          <small>Job {jobId}</small>
        </div>
      )}
      {message && <p className={status === 'FAILED' ? 'form-error' : 'topology-message'} role="status">{message}</p>}

      <div className="topology-wizard-actions">
        {phase === 'selecting' && <button type="button" disabled={!readyToRegister} onClick={register}><UploadCloud size={17} />Register and check evidence</button>}
        {phase === 'uploading' && <button type="button" disabled><UploadCloud size={17} />Uploading</button>}
        {jobId && !canOpenTopology(status) && status !== 'BUILDING' && <button type="button" onClick={build}><Play size={17} />{statusView.action}</button>}
        {status === 'BUILDING' && <button type="button" disabled><Play size={17} />Building topology</button>}
        {jobId && canOpenTopology(status) && <Link to={`/topology/${encodeURIComponent(jobId)}`}><Network size={17} />Open topology workbench</Link>}
      </div>
    </section>
  )
}

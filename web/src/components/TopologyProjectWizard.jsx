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
    setMessage('正在上传并预检五类证据…')
    try {
      const job = await createTopologyProject({ projectCode: projectCode.trim(), files })
      setJobId(job.job_id)
      setStatus(job.topology_status || 'REGISTERED')
      setPhase('registered')
      setMessage('资料已按角色隔离保存；下一步构建可查询拓扑。')
    } catch (error) {
      setPhase('selecting')
      setMessage(error.message)
    }
  }

  const build = async () => {
    if (!jobId) return
    setStatus('BUILDING')
    setPhase('building')
    setMessage('正在关联空间对象、光缆、束管、纤芯、熔接与端接…')
    try {
      await buildTopology(jobId)
      setStatus('READY')
      setPhase('ready')
      setMessage('构建完成。未知数据仍保持“未知”，没有被计入可用容量。')
    } catch (error) {
      setStatus('FAILED')
      setPhase('registered')
      setMessage(error.message)
    }
  }

  return (
    <section className="topology-project-wizard" aria-labelledby="topology-project-title">
      <div className="topology-wizard-heading">
        <div><small>FIBRE EVIDENCE PROJECT</small><h3 id="topology-project-title">建立全网光纤拓扑</h3></div>
        <Network size={24} aria-hidden="true" />
      </div>
      <p>适用于已有 GIS 成果和竣工资料的项目。五类文件不是任选附件：它们分别提供空间、光路、熔接、端接和主干关系证据。</p>

      <label className="topology-project-code">
        <span>工程编号</span>
        <input value={projectCode} onChange={(event) => setProjectCode(event.target.value)} placeholder="例如 EJA01-MRJ01" disabled={phase !== 'selecting'} />
        {touched && !projectCode.trim() && <small>请输入工程编号，用于隔离本次拓扑资料。</small>}
      </label>

      <div className="topology-role-grid">
        {TOPOLOGY_FILE_ROLES.map((role, index) => {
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
              <span className="topology-role-index">{String(index + 1).padStart(2, '0')}</span>
              <FileArchive size={18} aria-hidden="true" />
              <span className="topology-role-copy">
                <b>{role.label}</b>
                <small>{file ? `${file.name} · ${fileSize(file)}` : `${role.evidence} · ${role.format}`}</small>
                {error && <em>{error}</em>}
              </span>
              {file ? <CheckCircle2 size={18} aria-label="已选择" /> : <UploadCloud size={18} aria-label="选择文件" />}
            </label>
          )
        })}
      </div>

      {jobId && (
        <div className={`topology-build-state ${statusView.tone}`} role="status">
          <span><i />{statusView.label}</span>
          <p>{statusView.reason}</p>
          <small>任务 {jobId}</small>
        </div>
      )}
      {message && <p className={status === 'FAILED' ? 'form-error' : 'topology-message'} role="status">{message}</p>}

      <div className="topology-wizard-actions">
        {phase === 'selecting' && <button type="button" disabled={!readyToRegister} onClick={register}><UploadCloud size={17} />登记并预检资料</button>}
        {phase === 'uploading' && <button type="button" disabled><UploadCloud size={17} />正在上传</button>}
        {jobId && !canOpenTopology(status) && status !== 'BUILDING' && <button type="button" onClick={build}><Play size={17} />{statusView.action}</button>}
        {status === 'BUILDING' && <button type="button" disabled><Play size={17} />正在构建</button>}
        {jobId && canOpenTopology(status) && <Link to={`/topology/${encodeURIComponent(jobId)}`}><Network size={17} />打开拓扑工作台</Link>}
      </div>
    </section>
  )
}

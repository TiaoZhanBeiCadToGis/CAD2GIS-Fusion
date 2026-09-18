import { useState } from 'react'
import {
  AlertTriangle,
  Archive,
  CheckCircle2,
  ExternalLink,
  FileUp,
  LoaderCircle,
  ScanSearch,
} from 'lucide-react'
import { analyzePushpkJob, importPushpkJob, outputFileUrl } from '../api'

function bytes(value) {
  if (!Number.isFinite(value)) return '—'
  if (value >= 1024 ** 3) return `${(value / 1024 ** 3).toFixed(1)} GB`
  if (value >= 1024 ** 2) return `${(value / 1024 ** 2).toFixed(1)} MB`
  return `${Math.ceil(value / 1024)} KB`
}

export default function PushpkReviewPanel() {
  const [file, setFile] = useState(null)
  const [job, setJob] = useState(null)
  const [review, setReview] = useState(null)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')

  async function upload() {
    if (!file) return
    setBusy('upload')
    setError('')
    setReview(null)
    try {
      const result = await importPushpkJob(file)
      setJob(result)
    } catch (requestError) {
      setError(requestError.message || 'PushPK 工程导入失败。')
    } finally {
      setBusy('')
    }
  }

  async function analyze() {
    if (!job) return
    setBusy('analyze')
    setError('')
    try {
      setReview(await analyzePushpkJob(job.pushpk_job_id))
    } catch (requestError) {
      setError(requestError.message || 'PushPK 审查失败。')
    } finally {
      setBusy('')
    }
  }

  return <section className="pushpk-review" aria-labelledby="pushpk-title">
    <div className="pushpk-head"><div><small>ISOLATED IMPORT · NATIVE SCHEMA</small><h3 id="pushpk-title"><Archive size={18} />PushPK 工程独立复核</h3><p>上传 ZIP 后只读检查原生 GeoPackage、QGIS 工程与附件清单；不会重写原生图层或字段。</p></div><span>ZIP ONLY</span></div>
    <div className="pushpk-upload">
      <label><FileUp size={17} /><span><b>{file?.name || '选择 PushPK ZIP'}</b><small>{file ? bytes(file.size) : '不接受服务器本地路径'}</small></span><input type="file" accept=".zip,application/zip" onChange={(event) => setFile(event.target.files?.[0] || null)} /></label>
      <button type="button" onClick={upload} disabled={!file || Boolean(busy)}>{busy === 'upload' ? <><LoaderCircle className="spin" size={14} />安全导入中…</> : '创建隔离任务'}</button>
    </div>
    {error ? <p className="pushpk-error" role="alert"><AlertTriangle size={14} />{error}</p> : null}
    {job ? <div className="pushpk-job">
      <div className="pushpk-job-meta"><span><CheckCircle2 size={14} />{job.status}</span><code>{job.pushpk_job_id}</code><span>{job.file_count} 个文件</span><span>{bytes(job.uncompressed_size_bytes)} 解压规模</span></div>
      <div className="pushpk-limits"><span>压缩包上限 {bytes(job.limits.max_archive_bytes)}</span><span>文件数上限 {job.limits.max_entries}</span><span>解压上限 {bytes(job.limits.max_uncompressed_bytes)}</span></div>
      <button type="button" onClick={analyze} disabled={Boolean(busy)}>{busy === 'analyze' ? <><LoaderCircle className="spin" size={14} />规则审查中…</> : <><ScanSearch size={14} />启动只读智能审查</>}</button>
    </div> : null}
    {review ? <div className="pushpk-result">
      <div><small>原生图层</small><b>{review.native_layers.length}</b><span>{review.native_layers.join(' · ')}</span></div>
      <div><small>附件</small><b>{review.attachment_summary.total}</b><span>缺失 {review.attachment_summary.missing} · 不支持 {review.attachment_summary.unsupported}</span></div>
      <div><small>规则问题</small><b>{review.metrics.finding_count}</b><span>{review.profile} · {review.rule_version}</span></div>
      <div><small>字段映射缺口</small><b>{review.mapping_gaps.length}</b><span>{review.mapping_gaps.join(' · ') || '现有映射未发现缺口'}</span></div>
      <nav>{Object.entries(review.artifacts).map(([name, path]) => <a href={outputFileUrl(path)} target="_blank" rel="noreferrer" key={name}><ExternalLink size={12} />{name.toUpperCase()}</a>)}</nav>
    </div> : null}
  </section>
}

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
      setError(requestError.message || 'PushPK project import failed.')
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
      setError(requestError.message || 'PushPK review failed.')
    } finally {
      setBusy('')
    }
  }

  return <section className="pushpk-review" aria-labelledby="pushpk-title">
    <div className="pushpk-head"><div><small>ISOLATED IMPORT / NATIVE SCHEMA</small><h3 id="pushpk-title"><Archive size={18} />Independent PushPK project review</h3><p>Upload a ZIP to run read-only checks on its native GeoPackage, QGIS project and attachments. Original layers and fields are retained.</p></div><span>ZIP ONLY</span></div>
    <div className="pushpk-upload">
      <label><FileUp size={17} /><span><b>{file?.name || 'Choose PushPK ZIP'}</b><small>{file ? bytes(file.size) : 'Upload a ZIP file; server paths are not accepted'}</small></span><input type="file" accept=".zip,application/zip" onChange={(event) => setFile(event.target.files?.[0] || null)} /></label>
      <button type="button" onClick={upload} disabled={!file || Boolean(busy)}>{busy === 'upload' ? <><LoaderCircle className="spin" size={14} />Importing…</> : 'Create isolated job'}</button>
    </div>
    {error ? <p className="pushpk-error" role="alert"><AlertTriangle size={14} />{error}</p> : null}
    {job ? <div className="pushpk-job">
      <div className="pushpk-job-meta"><span><CheckCircle2 size={14} />{job.status}</span><code>{job.pushpk_job_id}</code><span>{job.file_count} files</span><span>{bytes(job.uncompressed_size_bytes)} uncompressed</span></div>
      <div className="pushpk-limits"><span>Archive size limit {bytes(job.limits.max_archive_bytes)}</span><span>File count limit {job.limits.max_entries}</span><span>Uncompressed size limit {bytes(job.limits.max_uncompressed_bytes)}</span></div>
      <button type="button" onClick={analyze} disabled={Boolean(busy)}>{busy === 'analyze' ? <><LoaderCircle className="spin" size={14} />Running rule checks…</> : <><ScanSearch size={14} />Run read-only review</>}</button>
    </div> : null}
    {review ? <div className="pushpk-result">
      <div><small>Native layers</small><b>{review.native_layers.length}</b><span>{review.native_layers.join(' / ')}</span></div>
      <div><small>Attachments</small><b>{review.attachment_summary.total}</b><span>Missing {review.attachment_summary.missing} / Unsupported {review.attachment_summary.unsupported}</span></div>
      <div><small>Rule findings</small><b>{review.metrics.finding_count}</b><span>{review.profile} / {review.rule_version}</span></div>
      <div><small>Field-mapping gaps</small><b>{review.mapping_gaps.length}</b><span>{review.mapping_gaps.join(' / ') || 'No gaps found in the current mapping'}</span></div>
      <nav>{Object.entries(review.artifacts).map(([name, path]) => <a href={outputFileUrl(path)} target="_blank" rel="noreferrer" key={name}><ExternalLink size={12} />{name.toUpperCase()}</a>)}</nav>
    </div> : null}
  </section>
}

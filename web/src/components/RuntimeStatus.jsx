import { AlertTriangle, CheckCircle2, RefreshCw, TerminalSquare } from 'lucide-react'

const REMEDIATION = {
  python: 'powershell -File project/scripts/setup-local-runtime.ps1 -InstallPythonDependencies',
  web: 'powershell -File project/scripts/setup-local-runtime.ps1 -InstallWebDependencies',
  model: 'powershell -File project/scripts/setup-local-runtime.ps1 -InstallOllama -PullModel -Model qwen3:4b',
  qgis: 'powershell -File project/scripts/setup-local-runtime.ps1 -InstallQgis',
  oda: 'Install ODA File Converter, then check again',
}

const CAPABILITIES = [
  { key: 'python', label: 'DXF', detail: 'Conversion engine' },
  { key: 'oda', label: 'DWG', detail: 'ODA converter' },
  { key: 'web', label: 'WEB', detail: 'Local workbench' },
  { key: 'qgis', label: 'QGIS', detail: 'Desktop review' },
  { key: 'model', label: 'AI', detail: 'Assisted-design model' },
]

function stateTone(state) {
  if (state === 'READY') return 'ready'
  if (state === 'INSTALLED' || state === 'DOWNLOADED') return 'available'
  return 'missing'
}

function stateLabel(state) {
  if (state === 'READY') return 'Ready'
  if (state === 'INSTALLED') return 'Installed / Not verified'
  if (state === 'DOWNLOADED') return 'Downloaded / Not verified'
  if (state === 'NEEDS_USER_ACTION') return 'Installation required'
  if (state === 'FAILED') return 'Check failed'
  return 'Not installed'
}

export default function RuntimeStatus({ status, loading = false, error = '', onRefresh }) {
  const components = status?.components || {}
  const requestedModel = status?.model?.requested || 'qwen3:4b'
  const modelDigest = components.model?.digest

  return (
    <section className="runtime-status" aria-label="Local capabilities">
      <div className="runtime-status-head">
        <div>
          <small>LOCAL CAPABILITY</small>
          <b>Local capability status</b>
        </div>
        <button type="button" onClick={onRefresh} disabled={loading} aria-label="Check local capabilities again">
          <RefreshCw size={12} className={loading ? 'is-spinning' : ''} />
          {loading ? 'Checking' : 'Check again'}
        </button>
      </div>

      <div className="runtime-capabilities">
        {CAPABILITIES.map((item) => {
          const component = components[item.key] || { state: 'NOT_FOUND' }
          const tone = loading && !status ? 'checking' : stateTone(component.state)
          return (
            <div className={`runtime-capability ${tone}`} key={item.key}>
              {tone === 'ready' ? <CheckCircle2 size={13} /> : <AlertTriangle size={13} />}
              <span><b>{item.label}</b><small>{item.detail}</small></span>
              <em>{loading && !status ? 'Checking' : stateLabel(component.state)}</em>
            </div>
          )
        })}
      </div>

      {error ? <p className="runtime-status-error">Status endpoint unavailable: {error}</p> : null}
      {status ? (
        <details className="runtime-remediation">
          <summary>
            <TerminalSquare size={12} />
            Model: {requestedModel}{modelDigest ? ` / ${modelDigest.slice(0, 12)}` : ''} / View unavailable capabilities
          </summary>
          <div>
            {CAPABILITIES.filter((item) => stateTone(components[item.key]?.state) !== 'ready').map((item) => (
              <p key={item.key}>
                <b>{item.label}</b>
                <code>{item.key === 'model' ? REMEDIATION.model.replace('qwen3:4b', requestedModel) : REMEDIATION[item.key]}</code>
                {item.key === 'oda' ? <a href="https://www.opendesign.com/guestfiles/oda_file_converter" target="_blank" rel="noreferrer">Official download</a> : null}
              </p>
            ))}
            {CAPABILITIES.every((item) => stateTone(components[item.key]?.state) === 'ready') ? <p>All local capabilities passed live checks.</p> : null}
          </div>
        </details>
      ) : null}
    </section>
  )
}

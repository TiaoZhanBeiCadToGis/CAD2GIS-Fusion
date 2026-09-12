import { AlertTriangle, CheckCircle2, RefreshCw, TerminalSquare } from 'lucide-react'

const REMEDIATION = {
  python: 'powershell -File project/scripts/setup-local-runtime.ps1 -InstallPythonDependencies',
  web: 'powershell -File project/scripts/setup-local-runtime.ps1 -InstallWebDependencies',
  model: 'powershell -File project/scripts/setup-local-runtime.ps1 -InstallOllama -PullModel -Model qwen3:4b',
  qgis: 'powershell -File project/scripts/setup-local-runtime.ps1 -InstallQgis',
  oda: '安装 ODA File Converter 后重新检测',
}

const CAPABILITIES = [
  { key: 'python', label: 'DXF', detail: '转换引擎' },
  { key: 'oda', label: 'DWG', detail: 'ODA 转换器' },
  { key: 'web', label: 'WEB', detail: '本机工作台' },
  { key: 'qgis', label: 'QGIS', detail: '桌面核验' },
  { key: 'model', label: 'AI', detail: '辅助设计模型' },
]

function stateTone(state) {
  if (state === 'READY') return 'ready'
  if (state === 'INSTALLED' || state === 'DOWNLOADED') return 'available'
  return 'missing'
}

function stateLabel(state) {
  if (state === 'READY') return '就绪'
  if (state === 'INSTALLED') return '已安装 · 待验证'
  if (state === 'DOWNLOADED') return '已下载 · 待验证'
  if (state === 'NEEDS_USER_ACTION') return '需人工安装'
  if (state === 'FAILED') return '检测失败'
  return '未安装'
}

export default function RuntimeStatus({ status, loading = false, error = '', onRefresh }) {
  const components = status?.components || {}
  const requestedModel = status?.model?.requested || 'qwen3:4b'
  const modelDigest = components.model?.digest

  return (
    <section className="runtime-status" aria-label="本机运行能力">
      <div className="runtime-status-head">
        <div>
          <small>LOCAL CAPABILITY</small>
          <b>本机能力状态</b>
        </div>
        <button type="button" onClick={onRefresh} disabled={loading} aria-label="重新检测本机能力">
          <RefreshCw size={12} className={loading ? 'is-spinning' : ''} />
          {loading ? '检测中' : '重新检测'}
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
              <em>{loading && !status ? '检测中' : stateLabel(component.state)}</em>
            </div>
          )
        })}
      </div>

      {error ? <p className="runtime-status-error">状态接口不可用：{error}</p> : null}
      {status ? (
        <details className="runtime-remediation">
          <summary>
            <TerminalSquare size={12} />
            AI 模型：{requestedModel}{modelDigest ? ` · ${modelDigest.slice(0, 12)}` : ''} · 查看未就绪项
          </summary>
          <div>
            {CAPABILITIES.filter((item) => stateTone(components[item.key]?.state) !== 'ready').map((item) => (
              <p key={item.key}>
                <b>{item.label}</b>
                <code>{item.key === 'model' ? REMEDIATION.model.replace('qwen3:4b', requestedModel) : REMEDIATION[item.key]}</code>
                {item.key === 'oda' ? <a href="https://www.opendesign.com/guestfiles/oda_file_converter" target="_blank" rel="noreferrer">官方下载</a> : null}
              </p>
            ))}
            {CAPABILITIES.every((item) => stateTone(components[item.key]?.state) === 'ready') ? <p>所有本机能力均已通过实际检测。</p> : null}
          </div>
        </details>
      ) : null}
    </section>
  )
}

import { useState } from 'react'

export default function ModelSetup({ model, models, refresh }) {
  const [status, setStatus] = useState('')
  const [platform, setPlatform] = useState('windows')
  const selected = models.find(item => item.id === model)
  const setup = selected?.installation?.platforms?.[platform]
  const copy = async command => {
    try { await navigator.clipboard.writeText(command); setStatus('此步骤命令已复制，请粘贴到对应终端') }
    catch { setStatus('请选中下方命令手动复制') }
  }
  return <details className="model-setup">
    <summary>首次使用？安装 Ollama 与本地模型</summary>
    <p>模型未安装或服务未启动时，转换会自动使用既有规则继续。安装完成后，请重新检测模型。</p>
    <p>所选模型约 {selected?.download_gb ?? '1.4'} GB；首次下载需要网络。请在运行转换服务的电脑上安装。</p>
    <label>命令运行环境 <select aria-label="命令运行环境" value={platform} onChange={event => { setPlatform(event.target.value); setStatus('') }}>
      <option value="windows">Windows · PowerShell</option><option value="linux">Linux · Bash / sh</option>
    </select></label>
    {setup?.steps.map((step, index) => <div key={`${platform}-${index}`}>
      <p>{step.label}</p><pre><code>{step.command}</code></pre>
      <div className="model-setup-actions"><button type="button" onClick={() => copy(step.command)}>复制步骤 {index + 1} 命令</button></div>
    </div>)}
    {!setup && <p>请先点击“检测本地模型”加载对应系统的安装步骤，或打开官方下载页。</p>}
    <div className="model-setup-actions">
      <a href="https://ollama.com/download" target="_blank" rel="noreferrer">安装 Ollama ↗</a>
      <button type="button" onClick={async () => { try { await refresh(); setStatus('模型检测已更新') } catch { setStatus('检测失败，请确认服务正在运行') } }}>检测本地模型</button>
    </div>
    <span role="status">{status}</span>
  </details>
}

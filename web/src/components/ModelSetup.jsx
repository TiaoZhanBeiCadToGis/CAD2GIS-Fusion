import { useState } from 'react'

export default function ModelSetup({ model, models, refresh }) {
  const [status, setStatus] = useState('')
  const [platform, setPlatform] = useState('windows')
  const selected = models.find(item => item.id === model)
  const setup = selected?.installation?.platforms?.[platform]
  const copy = async command => {
    try { await navigator.clipboard.writeText(command); setStatus('Command copied. Paste it into the matching terminal.') }
    catch { setStatus('Select and copy the command below.') }
  }
  return <details className="model-setup">
    <summary>Optional local setup: Ollama and a model</summary>
    <p>Conversion continues with existing rules if the local model is unavailable. Check the model again after setup.</p>
    <p>The selected model is approximately {selected?.download_gb ?? '1.4'} GB. Download it on the computer running the conversion service.</p>
    <label>Terminal environment <select aria-label="Terminal environment" value={platform} onChange={event => { setPlatform(event.target.value); setStatus('') }}>
      <option value="windows">Windows / PowerShell</option><option value="linux">Linux / Bash / sh</option>
    </select></label>
    {setup?.steps.map((step, index) => <div key={`${platform}-${index}`}>
      <p>{step.label}</p><pre><code>{step.command}</code></pre>
      <div className="model-setup-actions"><button type="button" onClick={() => copy(step.command)}>Copy step {index + 1} command</button></div>
    </div>)}
    {!setup && <p>Check the local model to load setup instructions, or open the official download page.</p>}
    <div className="model-setup-actions">
      <a href="https://ollama.com/download" target="_blank" rel="noreferrer">Install Ollama ↗</a>
      <button type="button" onClick={async () => { try { await refresh(); setStatus('Model check updated') } catch { setStatus('Check failed. Confirm the service is running.') } }}>Check local model</button>
    </div>
    <span role="status">{status}</span>
  </details>
}

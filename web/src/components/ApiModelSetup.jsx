import { useEffect, useState } from 'react'
import { getApiConfig, callModelApi } from '../api'

export default function ApiModelSetup({value, onChange}) {
  const [models, setModels] = useState([])
  const [status, setStatus] = useState('')
  const [busy, setBusy] = useState(false)
  const [configured, setConfigured] = useState(false)
  useEffect(() => {
    let cancelled = false
    getApiConfig().then(data => {
      if (cancelled) return
      setConfigured(data.configured)
      onChange(old => ({...old, baseUrl: old.baseUrl || data.base_url, model: old.model || data.model}))
    }).catch(() => {})
    return () => { cancelled = true }
  }, [onChange])
  const update = (key, text) => { onChange(old => ({...old, [key]: text})); setStatus('Configuration changed. Test the connection again.') }
  const run = async action => {
    setBusy(true); setStatus(action === 'test' ? 'Sending a semantic example. Waiting for the model…' : 'Loading models from the service…')
    try {
      const result = await callModelApi(action, value)
      if (action === 'list') {
        setModels(result.models)
        setStatus(`Loaded ${result.models.length} models. Select one and test a real request.`)
      } else setStatus(`Live call passed / ${result.model} / ${result.wall_seconds} s / ${result.usage?.total_tokens ?? '—'} tokens / FAT → ${result.response.business_layer}`)
    } catch(error) { setStatus(error.message) }
    finally { setBusy(false) }
  }
  return <div className="api-model-setup">
    <p>Supports the OpenAI Chat Completions protocol. Only semantic evidence for review candidates is sent to the configured service; the complete drawing stays local.</p>
    <label>API Base URL<input aria-label="API Base URL" value={value.baseUrl} onChange={e=>update('baseUrl',e.target.value)} placeholder="https://your-provider.example/v1" disabled={busy}/></label>
    <label>API Key<input aria-label="API Key" type="password" autoComplete="off" value={value.apiKey} onChange={e=>update('apiKey',e.target.value)} placeholder={configured ? 'Leave blank to use the server configuration' : 'Enter a key for this session'} disabled={busy}/></label>
    <label>Model ID<input aria-label="API model ID" list="api-model-ids" value={value.model} onChange={e=>update('model',e.target.value)} placeholder="Select a model or enter its ID" disabled={busy}/></label>
    <datalist id="api-model-ids">{models.map(model=><option key={model} value={model}/>)}</datalist>
    <div className="model-setup-actions"><button type="button" disabled={busy} onClick={()=>run('list')}>Load available models</button><button type="button" disabled={busy || !value.model} onClick={()=>run('test')}>Test live request</button></div>
    <p role="status">{status}</p>
    <small>Keys are not saved in browser local storage or conversion artifacts. Network failures preserve rule results and are recorded in the audit.</small>
  </div>
}

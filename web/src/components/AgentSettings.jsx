import { useEffect, useRef, useState } from 'react'
import { Settings2, X, ArrowUpRight, CheckCircle2 } from 'lucide-react'
import { agentConnectionRef, callModelApi, connectAgent, getAgentStatus, getHealth, testAgent, disconnectAgentSession } from '../api'

export default function AgentSettings() {
  const dialog = useRef(null)
  const trigger = useRef(null)
  const [tab, setTab] = useState('connection')
  const [service, setService] = useState(null)
  const [value, setValue] = useState({ baseUrl: '', apiKey: '', model: '' })
  const [models, setModels] = useState([])
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState(false)
  useEffect(() => {
    const open = () => { dialog.current.showModal(); getAgentStatus().then(setService).catch(() => {}) }
    window.addEventListener('open-agent-settings', open)
    if (new URLSearchParams(window.location.search).get('settings') === 'agent') open()
    return () => window.removeEventListener('open-agent-settings', open)
  }, [])
  function open() { dialog.current.showModal(); getAgentStatus().then(setService).catch(() => {}) }
  function close() { if (!busy) { setValue(old => ({ ...old, apiKey: '' })); dialog.current.close(); trigger.current?.focus() } }
  function change(key, text) { setValue(old => ({ ...old, [key]: text })); setMessage(''); setError(false) }
  async function run(action) {
    setBusy(true); setError(false); setMessage(action === 'list' ? 'Reading available models…' : 'Calling the model with a small test example…')
    try {
      const health = await getHealth()
      if (health.agent_connection_contract !== 1) {
        throw new Error('The webpage is newer than the running backend. Close the previous FiberWeave backend, then run Start-FiberWeave.cmd again. Your API key has not been sent. / 后端版本过旧，请重启 FiberWeave；本次尚未发送密钥。')
      }
      if (action === 'list') {
        const data = await callModelApi('list', value); setModels(data.models)
        setMessage(`${data.models.length} models available. Select one, or enter a model ID.`)
      } else if (action === 'connect') {
        const result = await callModelApi('test', value)
        setMessage(`Model test passed (${result.model}). Saving the Agent connection…`)
        await connectAgent(value)
        setValue(old => ({ ...old, apiKey: '' }))
        setService(await getAgentStatus())
        setMessage(`Connected. Test answered by ${result.model} in ${result.wall_seconds}s. This connection now serves conversion, review and design.`)
      } else if (action === 'deployment') {
        await disconnectAgentSession(); setService(await getAgentStatus()); setMessage('Using the deployment connection.')
      } else {
        const result = await testAgent(); setMessage(`Test passed. Actual response: ${result.model}, ${result.wall_seconds}s.`)
      }
    } catch (err) { setError(true); setMessage(err.message) }
    finally { setBusy(false) }
  }
  return <>
    <button ref={trigger} className="agent-settings-trigger" type="button" aria-label="Agent settings" onClick={open}><Settings2 size={18} /><span>Agent settings</span></button>
    <dialog ref={dialog} className="agent-settings-dialog" aria-labelledby="agent-settings-title" onCancel={event => { event.preventDefault(); close() }} onClick={event => { if (event.target === dialog.current) close() }}>
      <header><div><p>FIBERWEAVE</p><h2 id="agent-settings-title">Agent connection</h2></div><button aria-label="Close settings" type="button" onClick={close} disabled={busy}><X size={22} /></button></header>
      <div className="settings-tabs"><button type="button" aria-pressed={tab === 'connection'} onClick={() => setTab('connection')}>Connect an API</button><button type="button" aria-pressed={tab === 'deployment'} onClick={() => setTab('deployment')}>Deployment guide</button></div>
      {tab === 'connection' ? <>
        <section className="active-connection">{service?.ready ? <CheckCircle2 size={20} /> : <Settings2 size={20} />}<div><strong>{!service ? 'Reading connection…' : service.ready ? service.model : 'No active connection'}</strong><p>{service?.ready ? `${agentConnectionRef() ? 'Session API' : 'Deployment API'}: ${service.service}` : 'Connect your API below, or configure the server.'}</p></div></section>
        <div className="settings-actions"><button type="button" disabled={busy || !service?.ready} onClick={() => run('test')}>Test active connection</button>{agentConnectionRef() && <button type="button" disabled={busy} onClick={() => run('deployment')}>Disconnect session API</button>}</div>
        <p className="settings-description">Use an OpenAI-compatible Chat Completions API. Selected object evidence is sent only when you enable or run the Agent.</p>
        <label>Base URL<input type="url" value={value.baseUrl} onChange={e => change('baseUrl', e.target.value)} placeholder="https://api.deepseek.com/v1" disabled={busy} /></label>
        <label>API key<input type="password" autoComplete="off" value={value.apiKey} onChange={e => change('apiKey', e.target.value)} placeholder="Enter your API key" disabled={busy} /></label>
        <label>Model<input list="session-models" value={value.model} onChange={e => change('model', e.target.value)} placeholder="Select or enter a model ID" disabled={busy} /></label>
        <datalist id="session-models">{models.map(model => <option key={model} value={model} />)}</datalist>
        <div className="settings-actions"><button type="button" disabled={busy || !value.baseUrl || !value.apiKey} onClick={() => run('list')}>Load models</button><button type="button" className="primary-action" disabled={busy || !value.baseUrl || !value.apiKey || !value.model} onClick={() => run('connect')}>{busy ? 'Working…' : 'Test & use connection'}</button></div>
        <p className="settings-note">Your key stays in server memory for up to 8 hours. It is never stored in browser storage or project outputs. Restarting the service clears it.</p>
      </> : <section className="deployment-guide"><h3>One server, no user installs.</h3><p>Configure these environment variables on the FiberWeave server, then restart it. Users can choose the deployment connection without installing a model.</p><pre>{'FIBERWEAVE_AGENT_BASE_URL=https://your-provider/v1\nFIBERWEAVE_AGENT_API_KEY=your-server-key\nFIBERWEAVE_AGENT_MODEL=your-model-id'}</pre><h3>Qwen on Alibaba Cloud</h3><p>Use the compatible endpoint for your region and a model available in your account.</p><a href="https://www.alibabacloud.com/help/en/model-studio/compatibility-of-openai-with-dashscope" target="_blank" rel="noreferrer">Provider configuration guide <ArrowUpRight size={16} /></a><h3>Local deployment</h3><p>A local OpenAI-compatible model server can use this same form. A model listing confirms availability; the connection test confirms an actual response.</p></section>}
      {message && <p className={error ? 'settings-message error' : 'settings-message'} role={error ? 'alert' : 'status'}>{message}</p>}
    </dialog>
  </>
}

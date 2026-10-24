import { useEffect, useState } from 'react'
import { Bot, CheckCircle2 } from 'lucide-react'
import { getAgentStatus, testAgent } from '../api'

export default function AgentService({ onReady }) {
  const [service, setService] = useState(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  useEffect(() => {
    let active = true
    const refresh = () => getAgentStatus().then(data => { if (active) { setService(data); onReady?.(data.ready) } })
      .catch(error => { if (active) setMessage(error.message) })
    refresh()
    window.addEventListener('agent-connection-changed', refresh)
    return () => { active = false; window.removeEventListener('agent-connection-changed', refresh) }
  }, [onReady])
  async function verify() {
    setBusy(true); setMessage('Calling the model with a test example…')
    try {
      const result = await testAgent()
      setMessage(`Test passed: ${result.model} identified FAT as BOITE in ${result.wall_seconds}s.`)
    } catch (error) { setMessage(error.message) }
    finally { setBusy(false) }
  }
  return <div className="agent-service">
    <div><Bot size={20} /><strong>Online Agent</strong><span>{service?.model || 'No model configured'}</span></div>
    <p>{service?.ready ? '已配置连接。每次任务会记录实际响应模型与结果。' : '可填写自己的 API，也可使用部署方配置的连接，无需在本机安装模型。'}</p>
    <button type="button" disabled={!service?.ready || busy} onClick={verify}><CheckCircle2 size={16} />{busy ? 'Testing…' : 'Test connection'}</button>
    <button type="button" onClick={() => window.dispatchEvent(new Event('open-agent-settings'))}>API & deployment settings</button>
    {message && <p role="status">{message}</p>}
  </div>
}

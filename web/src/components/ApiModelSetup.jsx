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
  const update = (key, text) => { onChange(old => ({...old, [key]: text})); setStatus('配置已更改，请重新测试') }
  const run = async action => {
    setBusy(true); setStatus(action === 'test' ? '正在发送真实语义示例，请等待模型回答…' : '正在读取服务端模型列表…')
    try {
      const result = await callModelApi(action, value)
      if (action === 'list') {
        setModels(result.models)
        setStatus(`已读取 ${result.models.length} 个模型；请选择后进行真实测试`)
      } else setStatus(`真实调用通过 · ${result.model} · ${result.wall_seconds} 秒 · ${result.usage?.total_tokens ?? '—'} tokens · FAT → ${result.response.business_layer}`)
    } catch(error) { setStatus(error.message) }
    finally { setBusy(false) }
  }
  return <div className="api-model-setup">
    <p>兼容 OpenAI Chat Completions 协议。启用后，仅将待核验对象的语义证据发送到所填服务，不上传整份图纸。</p>
    <label>API Base URL<input aria-label="API Base URL" value={value.baseUrl} onChange={e=>update('baseUrl',e.target.value)} placeholder="https://your-provider.example/v1" disabled={busy}/></label>
    <label>API Key<input aria-label="API Key" type="password" autoComplete="off" value={value.apiKey} onChange={e=>update('apiKey',e.target.value)} placeholder={configured ? '留空使用该服务的服务器配置' : '填写密钥；只用于本次会话'} disabled={busy}/></label>
    <label>模型 ID<input aria-label="API 模型 ID" list="api-model-ids" value={value.model} onChange={e=>update('model',e.target.value)} placeholder="读取模型列表后选择，也可直接填写" disabled={busy}/></label>
    <datalist id="api-model-ids">{models.map(model=><option key={model} value={model}/>)}</datalist>
    <div className="model-setup-actions"><button type="button" disabled={busy} onClick={()=>run('list')}>读取可用模型</button><button type="button" disabled={busy || !value.model} onClick={()=>run('test')}>真实调用测试</button></div>
    <p role="status">{status}</p>
    <small>密钥不保存在浏览器本地存储或转换产物中。网络故障不会删除规则结果，失败原因会进入审计。</small>
  </div>
}

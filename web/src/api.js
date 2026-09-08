const API_ROOT = import.meta.env.VITE_API_ROOT || '/api'

async function parseResponse(response) {
  const body = await response.json().catch(() => ({}))
  if (!response.ok) {
    const message = body.detail || body.message || `请求失败 (${response.status})`
    throw new Error(message)
  }
  return body
}

export async function getHealth() {
  return parseResponse(await fetch(`${API_ROOT}/health`))
}

export async function createJob(options) {
  const form = new FormData()
  if (options.file) form.append('file', options.file)
  if (options.inputPath) form.append('input_path', options.inputPath)
  form.append('output_format', options.outputFormat || 'gpkg')
  form.append('profile', options.profile || 'auto')
  form.append('enable_llm', String(Boolean(options.enableLlm)))
  form.append('keep_legend', String(Boolean(options.keepLegend)))
  if (options.llmModel) form.append('llm_model', options.llmModel)
  form.append('llm_provider', options.llmProvider || 'ollama')
  if (options.apiBaseUrl) form.append('llm_base_url', options.apiBaseUrl)
  if (options.apiKey) form.append('llm_api_key', options.apiKey)
  if (options.sourceEpsg) form.append('source_epsg', String(options.sourceEpsg))
  if (options.targetEpsg) form.append('target_epsg', String(options.targetEpsg))
  return parseResponse(await fetch(`${API_ROOT}/jobs`, { method: 'POST', body: form }))
}

export async function getJob(jobId) {
  return parseResponse(await fetch(`${API_ROOT}/jobs/${encodeURIComponent(jobId)}`, { cache: 'no-store' }))
}

export function fileUrl(jobId, relativePath) {
  const safePath = relativePath.split('/').map(encodeURIComponent).join('/')
  return `${API_ROOT}/files/${encodeURIComponent(jobId)}/${safePath}`
}

export { API_ROOT }

export async function inspectDrawing({file, inputPath}) {
  const form = new FormData()
  if (file) form.append('file', file)
  if (inputPath) form.append('input_path', inputPath)
  return parseResponse(await fetch(`${API_ROOT}/inspect`, {method:'POST',body:form}))
}
export async function getModels() { return parseResponse(await fetch(`${API_ROOT}/models`)) }
export async function getApiConfig() { return parseResponse(await fetch(`${API_ROOT}/models/api/config`)) }
export async function callModelApi(action, {baseUrl, apiKey, model}) {
  const form = new FormData()
  if (baseUrl) form.append('base_url', baseUrl)
  if (apiKey) form.append('api_key', apiKey)
  if (model) form.append('model', model)
  return parseResponse(await fetch(`${API_ROOT}/models/api/${action}`, {method:'POST',body:form}))
}
export async function cancelJob(id) { return parseResponse(await fetch(`${API_ROOT}/jobs/${encodeURIComponent(id)}/cancel`,{method:'POST'})) }
export async function evaluateLabels(id,file) {
 const form=new FormData();form.append('file',file)
 return parseResponse(await fetch(`${API_ROOT}/jobs/${encodeURIComponent(id)}/evaluate`,{method:'POST',body:form}))
}

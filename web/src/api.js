const API_ROOT = import.meta.env.VITE_API_ROOT || '/api'

async function parseResponse(response) {
  const body = await response.json().catch(() => ({}))
  if (!response.ok) {
    const detail = body.detail
    const message = typeof detail === 'string'
      ? detail
      : detail?.message || body.message || `请求失败 (${response.status})`
    const error = new Error(message)
    error.status = response.status
    error.code = detail?.code || body.code || ''
    error.context = detail?.context || body.context || {}
    throw error
  }
  return body
}

export async function getHealth() {
  return parseResponse(await fetch(`${API_ROOT}/health`))
}

export async function getRuntimeStatus({ probe = false, signal } = {}) {
  const query = probe ? '?probe=true' : ''
  return parseResponse(await fetch(`${API_ROOT}/runtime${query}`, { cache: 'no-store', signal }))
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

export async function createTopologyProject({ projectCode, files }) {
  const form = new FormData()
  form.append('project_code', projectCode)
  for (const [role, file] of Object.entries(files)) form.append(role, file)
  return parseResponse(await fetch(`${API_ROOT}/topology-projects`, { method: 'POST', body: form }))
}

export async function getTopologyStatus(jobId, { signal } = {}) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/topology/status`,
    { cache: 'no-store', signal },
  ))
}

export async function buildTopology(jobId) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/topology/build`,
    {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({}),
    },
  ))
}

export async function getTopologyOverview(jobId, { pm, signal } = {}) {
  const params = new URLSearchParams()
  if (pm) params.set('pm', pm)
  const query = params.size ? `?${params}` : ''
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/topology${query}`,
    { cache: 'no-store', signal },
  ))
}

export async function searchTopology(jobId, text, { signal, limit = 50 } = {}) {
  const params = new URLSearchParams({ q: text, limit: String(limit) })
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/topology/search?${params}`,
    { cache: 'no-store', signal },
  ))
}

export async function getTopologyObject(jobId, objectCode, { signal } = {}) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/topology/objects/${encodeURIComponent(objectCode)}`,
    { cache: 'no-store', signal },
  ))
}

export async function getFibreMatrix(jobId, cableCode, { signal } = {}) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/topology/cables/${encodeURIComponent(cableCode)}/fibres`,
    { cache: 'no-store', signal },
  ))
}

export async function traceFibre(jobId, fibreId, { direction = 'BOTH', signal } = {}) {
  const params = new URLSearchParams({ direction })
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/topology/fibres/${encodeURIComponent(fibreId)}/trace?${params}`,
    { cache: 'no-store', signal },
  ))
}

export async function getTopologyCorridor(jobId, cableCode, { signal } = {}) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/topology/cables/${encodeURIComponent(cableCode)}/corridor`,
    { cache: 'no-store', signal },
  ))
}

export async function getTopologySegments(jobId, cableCode, { signal } = {}) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/topology/cables/${encodeURIComponent(cableCode)}/segments`,
    { cache: 'no-store', signal },
  ))
}

export async function getTopologyQuality(jobId, {
  signal,
  severity,
  code,
  objectKind,
  pm,
  blocksDesign,
} = {}) {
  const params = new URLSearchParams()
  if (severity) params.set('severity', severity)
  if (code) params.set('code', code)
  if (objectKind) params.set('object_kind', objectKind)
  if (pm) params.set('pm', pm)
  if (typeof blocksDesign === 'boolean') params.set('blocks_design', String(blocksDesign))
  const query = params.size ? `?${params}` : ''
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/topology/quality${query}`,
    { cache: 'no-store', signal },
  ))
}

export async function analyzeReview(jobId, payload, options = {}) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/review/analyze`,
    {
      ...options,
      method: 'POST',
      headers: { 'content-type': 'application/json', ...options.headers },
      body: JSON.stringify(payload),
    },
  ))
}

export async function getReview(jobId, options = {}) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/review`,
    { cache: 'no-store', ...options },
  ))
}

export async function decideReviewFinding(jobId, findingId, payload, options = {}) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/review/findings/${encodeURIComponent(findingId)}/decision`,
    {
      ...options,
      method: 'POST',
      headers: { 'content-type': 'application/json', ...options.headers },
      body: JSON.stringify(payload),
    },
  ))
}

export async function analyzeDesign(jobId) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/design/analyze`,
    { method: 'POST' },
  ))
}

export async function getDesign(jobId, { signal } = {}) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/design`,
    { cache: 'no-store', signal },
  ))
}

export async function decideDesignGap(jobId, gapId, decision) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/design/gaps/${encodeURIComponent(gapId)}/decision`,
    {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(decision),
    },
  ))
}

export async function generateDesignScenario(jobId, request) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/design/scenarios`,
    {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(request),
    },
  ))
}

export async function reviewDesignCandidate(jobId, request) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/design/review`,
    {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(request),
    },
  ))
}

export async function createDesignVersion(jobId, request) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/design/versions`,
    {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(request),
    },
  ))
}

export async function generateAiScenarios(jobId, payload) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/design/ai/scenarios`,
    {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(payload),
    },
  ))
}

export async function getAiRun(jobId, runId, { signal } = {}) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/design/ai/runs/${encodeURIComponent(runId)}`,
    { cache: 'no-store', signal },
  ))
}

export async function reviseAiRun(jobId, runId, payload) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/design/ai/runs/${encodeURIComponent(runId)}/revise`,
    {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(payload),
    },
  ))
}

export async function generateSoftInsights(jobId, payload = {}) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/review/insights`,
    {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(payload),
    },
  ))
}

export async function decideSoftInsight(jobId, insightId, payload) {
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/review/insights/${encodeURIComponent(insightId)}/decision`,
    {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(payload),
    },
  ))
}

export async function evaluateReviewGroundTruth(jobId, file) {
  const form = new FormData()
  form.append('file', file)
  return parseResponse(await fetch(
    `${API_ROOT}/jobs/${encodeURIComponent(jobId)}/review/ground-truth/evaluate`,
    { method: 'POST', body: form },
  ))
}

export async function importPushpkJob(file) {
  const form = new FormData()
  form.append('file', file)
  return parseResponse(await fetch(
    `${API_ROOT}/review/pushpk/jobs`, { method: 'POST', body: form },
  ))
}

export async function analyzePushpkJob(pushpkJobId) {
  return parseResponse(await fetch(
    `${API_ROOT}/review/pushpk/jobs/${encodeURIComponent(pushpkJobId)}/analyze`,
    { method: 'POST' },
  ))
}

export function fileUrl(jobId, relativePath) {
  const safePath = relativePath.split('/').map(encodeURIComponent).join('/')
  return `${API_ROOT}/files/${encodeURIComponent(jobId)}/${safePath}`
}

export function outputFileUrl(relativePath) {
  const safePath = relativePath.split('/').map(encodeURIComponent).join('/')
  return `${API_ROOT}/files/${safePath}`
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

function csvRows(text) {
  const rows = []; let row = [], cell = '', quoted = false
  for (let i = 0; i < text.length; i++) {
    const c = text[i]
    if (c === '"') { if (quoted && text[i + 1] === '"') { cell += '"'; i++ } else quoted = !quoted }
    else if (!quoted && c === ',') { row.push(cell); cell = '' }
    else if (!quoted && (c === '\n' || c === '\r')) {
      if (c === '\r' && text[i + 1] === '\n') i++
      row.push(cell); if (row.some(v => v.trim())) rows.push(row); row = []; cell = ''
    } else cell += c
  }
  if (quoted) throw Error('CSV 引号未闭合')
  row.push(cell); if (row.some(v => v.trim())) rows.push(row)
  return rows
}
export function parsePoints(text, format, sourceHash) {
  let points
  text = text.replace(/^\uFEFF/, '')
  if (format.toLowerCase() === 'csv') {
    const [header, ...rows] = csvRows(text)
    if (!header) throw Error('点表为空')
    points = rows.map(row => Object.fromEntries(header.map((key, i) => [key.trim(), row[i] ?? ''])))
  } else { const data = JSON.parse(text); if(data.source_sha256 && String(data.source_sha256).toLowerCase()!==sourceHash.toLowerCase())throw Error('点表文件属于另一份原件 source SHA'); points = Array.isArray(data) ? data : data.points }
  if (!Array.isArray(points)) throw Error('文件需要 points 点表')
  const ids = new Set()
  return points.map(raw => {
    const p = { ...raw, id:String(raw.id || '').trim(), role:String(raw.role || '').trim() }
    if (!p.id || ids.has(p.id)) throw Error('点号为空或重复')
    ids.add(p.id)
    if (!['control', 'check'].includes(p.role)) throw Error('角色必须为 control 或 check')
    if (raw.source_sha256 && raw.source_sha256.toLowerCase() !== sourceHash.toLowerCase()) throw Error('点表属于另一份原件 source SHA')
    for (const key of ['source_x', 'source_y', 'target_x', 'target_y']) {
      if (raw[key] === '' || raw[key] == null || !Number.isFinite(Number(raw[key]))) throw Error('点坐标必须为有限数值')
      p[key] = Number(raw[key])
    }
    p.evidence = String(raw.evidence || '').trim()
    if (!p.evidence) throw Error('每个点需要测量或参考来源说明')
    p.reference_kind = ['survey', 'basemap', 'other'].includes(raw.reference_kind) ? raw.reference_kind : 'other'
    p.source_sha256 = sourceHash.toLowerCase()
    return p
  })
}
export function previewIsCurrent(state) {
  return Boolean(!state.dirty && state.preview?.preview_sha256 && state.report?.report_sha256 &&
    state.preview.revision === state.revision && state.preview.report_sha256 === state.report.report_sha256)
}
export function sourceBusinessIds(source) { return [...new Set(source.properties?.business_ids || [])] }
export function sourceQuery({layout,query='',offset=0,bbox}) {
  const params=new URLSearchParams({layout,limit:'2000',offset:String(offset)})
  if(query)params.set('q',query)
  else if(bbox)params.set('bbox',bbox.join(','))
  return params
}

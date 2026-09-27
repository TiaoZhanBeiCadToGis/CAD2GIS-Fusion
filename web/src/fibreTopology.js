export function capacityBuckets(summary = {}) {
  const capacity = Number.isFinite(summary.capacity) ? summary.capacity : null
  const used = Number.isFinite(summary.used_count) ? summary.used_count : null
  const availableConfirmed = Number.isFinite(summary.available_confirmed_count)
    ? summary.available_confirmed_count
    : null
  const reserved = Number.isFinite(summary.reserved_count) ? summary.reserved_count : 0
  const connected = Number.isFinite(summary.connected_count) ? summary.connected_count : 0
  let unknown = Number.isFinite(summary.unknown_count) ? summary.unknown_count : null
  if (unknown === null && capacity !== null && used === null && availableConfirmed === null) {
    unknown = capacity
  }
  return { capacity, used, availableConfirmed, reserved, connected, unknown }
}


export function fibreCellState(fibre = {}) {
  if (fibre.certainty === 'CONFLICT') return { tone: 'conflict', label: '冲突' }
  if (fibre.service_state === 'UNKNOWN' || fibre.certainty === 'UNKNOWN') {
    return { tone: 'unknown', label: '未知' }
  }
  if (fibre.service_state === 'AVAILABLE_CONFIRMED' && fibre.certainty === 'CONFIRMED') {
    return { tone: 'available', label: '明确可用' }
  }
  if (fibre.service_state === 'IN_SERVICE') return { tone: 'used', label: '在用' }
  if (fibre.service_state === 'RESERVED') return { tone: 'reserved', label: '预留' }
  if (['SPLICED', 'PASSAGE', 'TERMINATED'].includes(fibre.connection_state)) {
    return { tone: 'connected', label: '连接占用' }
  }
  return { tone: 'unknown', label: '未知' }
}


export function buildTopologyTree(overview = {}) {
  const sourceEdges = Array.isArray(overview.edges) ? overview.edges : []
  const nodes = new Map()
  const corridors = {}
  const edges = sourceEdges.map((edge) => {
    const item = {
      id: edge.edge_id || edge.cable_code,
      code: edge.cable_code,
      origin: edge.origin || 'UNKNOWN',
      extremity: edge.extremity || 'UNKNOWN',
      refPm: edge.ref_pm || null,
      corridorId: edge.infrastructure_code || null,
    }
    if (!nodes.has(item.origin)) nodes.set(item.origin, { code: item.origin, outgoing: [] })
    if (!nodes.has(item.extremity)) nodes.set(item.extremity, { code: item.extremity, outgoing: [] })
    nodes.get(item.origin).outgoing.push(item.code)
    if (item.corridorId) (corridors[item.corridorId] ||= []).push(item.code)
    return item
  })
  for (const node of nodes.values()) node.outgoing.sort()
  for (const members of Object.values(corridors)) members.sort()
  return {
    nodes: [...nodes.values()].sort((a, b) => a.code.localeCompare(b.code)),
    edges: edges.sort((a, b) => a.code.localeCompare(b.code)),
    corridors,
  }
}

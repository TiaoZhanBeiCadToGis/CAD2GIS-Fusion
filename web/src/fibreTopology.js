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
  if (fibre.certainty === 'CONFLICT') return { tone: 'conflict', label: 'Conflict' }
  if (fibre.service_state === 'UNKNOWN' || fibre.certainty === 'UNKNOWN') {
    return { tone: 'unknown', label: 'Unknown' }
  }
  if (fibre.service_state === 'AVAILABLE_CONFIRMED' && fibre.certainty === 'CONFIRMED') {
    return { tone: 'available', label: 'Confirmed available' }
  }
  if (fibre.service_state === 'IN_SERVICE') return { tone: 'used', label: 'In service' }
  if (fibre.service_state === 'RESERVED') return { tone: 'reserved', label: 'Reserved' }
  if (['SPLICED', 'PASSAGE', 'TERMINATED'].includes(fibre.connection_state)) {
    return { tone: 'connected', label: 'Connection occupied' }
  }
  return { tone: 'unknown', label: 'Unknown' }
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


export function topologyDeviceKind(code = '') {
  const normalized = code.toUpperCase()
  if (normalized.startsWith('JAD-MAR-') || normalized.startsWith('SITE')) return 'PM'
  if (normalized.startsWith('BPE')) return 'BPE'
  if (normalized.startsWith('PBO')) return 'PBO'
  return 'NODE'
}


export function buildTopologyHierarchy(overview = {}, selectedPm = '') {
  const edges = Array.isArray(overview.edges) ? overview.edges : []
  const scoped = selectedPm ? edges.filter((edge) => !edge.ref_pm || edge.ref_pm === selectedPm) : edges
  const outgoing = new Map()
  const incoming = new Set()
  for (const edge of scoped) {
    if (!outgoing.has(edge.origin)) outgoing.set(edge.origin, [])
    outgoing.get(edge.origin).push(edge)
    incoming.add(edge.extremity)
  }
  for (const values of outgoing.values()) values.sort((a, b) => a.cable_code.localeCompare(b.cable_code))
  const pmRoots = [...new Set(scoped.flatMap((edge) => [edge.origin, edge.extremity]))]
    .filter((code) => topologyDeviceKind(code) === 'PM')
    .sort()
  const roots = selectedPm
    ? [selectedPm]
    : pmRoots.length
      ? pmRoots
      : [...outgoing.keys()].filter((code) => !incoming.has(code)).sort()
  const fallbackRoots = roots.length ? roots : [...outgoing.keys()].sort().slice(0, 1)

  function node(code, path) {
    const nextPath = new Set(path)
    nextPath.add(code)
    return {
      code,
      kind: topologyDeviceKind(code),
      children: (outgoing.get(code) || [])
        .filter((edge) => !nextPath.has(edge.extremity))
        .map((edge) => ({
          cableCode: edge.cable_code,
          edgeId: edge.edge_id || edge.cable_code,
          node: node(edge.extremity, nextPath),
        })),
    }
  }

  return fallbackRoots.map((code) => node(code, new Set()))
}


export function focusedTopologyEdges(edges = [], selectedCode, hops = 1) {
  if (!selectedCode) return [...edges].sort((a, b) => a.cable_code.localeCompare(b.cable_code))
  const selectedEdges = edges.filter((edge) => edge.cable_code === selectedCode)
  let frontier = new Set()
  const included = new Set()
  if (selectedEdges.length) {
    for (const edge of selectedEdges) {
      included.add(edge.edge_id || edge.cable_code)
      frontier.add(edge.origin)
      frontier.add(edge.extremity)
    }
  } else {
    frontier.add(selectedCode)
  }
  for (let depth = 0; depth < Math.max(1, hops); depth += 1) {
    const next = new Set()
    for (const edge of edges) {
      if (!frontier.has(edge.origin) && !frontier.has(edge.extremity)) continue
      included.add(edge.edge_id || edge.cable_code)
      next.add(edge.origin)
      next.add(edge.extremity)
    }
    frontier = next
  }
  return edges
    .filter((edge) => included.has(edge.edge_id || edge.cable_code))
    .sort((a, b) => a.cable_code.localeCompare(b.cable_code))
}


export function capacityLedgerGroups(ledger) {
  if (!ledger) return []
  const service = ledger.service || {}
  const connection = ledger.connection || {}
  return [
    {
      key: 'service',
      title: 'Service usage ledger',
      coverage: service.coverage_ratio,
      rows: [
        ['inService', 'In service', service.in_service_count],
        ['reserved', 'Reserved', service.reserved_count],
        ['available', 'Confirmed available', service.available_confirmed_count],
        ['notApplicable', 'Not applicable', service.not_applicable_count],
        ['unknown', 'Unknown', service.unknown_count],
      ].map(([key, label, value]) => ({ key, label, value })),
    },
    {
      key: 'connection',
      title: 'Physical connection ledger',
      coverage: connection.coverage_ratio,
      rows: [
        ['unconnected', 'Unconnected', connection.unconnected_count],
        ['passage', 'Pass-through', connection.passage_count],
        ['spliced', 'Spliced', connection.spliced_count],
        ['terminated', 'Terminated', connection.terminated_count],
        ['stored', 'Stored', connection.stored_count],
        ['unknown', 'Unknown', connection.unknown_count],
      ].map(([key, label, value]) => ({ key, label, value })),
    },
  ]
}


const DESIGN_BLOCKING_CODES = new Set([
  'CABLE_USAGE_EXCEEDS_CAPACITY',
  'CONNECTION_LEDGER_UNBALANCED',
  'FIBRE_OUTSIDE_CAPACITY',
  'FIBRE_STATE_COVERAGE_INCOMPLETE',
  'MULTIPLE_CONFIRMED_SPLICES',
  'SERVICE_LEDGER_UNBALANCED',
])

export function issueBlocksDesign(issue = {}) {
  return issue.blocks_design === true || issue.severity === 'ERROR' || DESIGN_BLOCKING_CODES.has(issue.code)
}


export function filterQualityIssues(issues = [], filters = {}) {
  return issues.filter((issue) => {
    if (filters.severity && issue.severity !== filters.severity) return false
    if (filters.code && issue.code !== filters.code) return false
    if (filters.objectKind && issue.object_kind !== filters.objectKind) return false
    if (filters.pm && issue.pm_code !== filters.pm) return false
    if (filters.blocksDesign === true && !issueBlocksDesign(issue)) return false
    return true
  })
}

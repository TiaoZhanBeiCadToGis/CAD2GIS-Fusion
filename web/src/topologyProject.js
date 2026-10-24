export const TOPOLOGY_FILE_ROLES = Object.freeze([
  {
    key: 'gis',
    label: 'Eight-layer GIS delivery',
    evidence: 'Spatial objects and cable geometry',
    accept: '.zip,.gpkg',
    format: 'ZIP / GPKG',
    extensions: ['.zip', '.gpkg'],
  },
  {
    key: 'routes_optiques',
    label: 'Optical routes',
    evidence: 'Fibre service states and routes',
    accept: '.xlsx',
    format: 'XLSX',
    extensions: ['.xlsx'],
  },
  {
    key: 'plans_de_boite',
    label: 'Closure splice plans',
    evidence: 'Closure splices and pass-through connections',
    accept: '.xlsx',
    format: 'XLSX',
    extensions: ['.xlsx'],
  },
  {
    key: 'plan_de_baie',
    label: 'Rack termination plan',
    evidence: 'Racks, trays and terminations',
    accept: '.xlsx',
    format: 'XLSX',
    extensions: ['.xlsx'],
  },
  {
    key: 'synoptique',
    label: 'Backbone schematic',
    evidence: 'Equipment and backbone cable connections',
    accept: '.xlsx',
    format: 'XLSX',
    extensions: ['.xlsx'],
  },
])

function extension(filename = '') {
  const dot = filename.lastIndexOf('.')
  return dot < 0 ? '' : filename.slice(dot).toLowerCase()
}

export function validateTopologySelection(files = {}) {
  const errors = {}
  const filenameRoles = new Map()

  for (const role of TOPOLOGY_FILE_ROLES) {
    const file = files[role.key]
    if (!file) {
      errors[role.key] = `Choose ${role.label} (${role.format})`
      continue
    }
    if (!role.extensions.includes(extension(file.name))) {
      errors[role.key] = `${role.label} requires ${role.format}`
      continue
    }
    if (file.size === 0) {
      errors[role.key] = `${role.label} cannot be empty`
      continue
    }
    const normalized = file.name.toLowerCase()
    const duplicateRole = filenameRoles.get(normalized)
    if (duplicateRole) {
      errors[role.key] = `The filename duplicates ${duplicateRole}. Check the selected evidence role.`
    } else {
      filenameRoles.set(normalized, role.label)
    }
  }

  return { valid: Object.keys(errors).length === 0, errors }
}

const STATUS_PRESENTATIONS = Object.freeze({
  READY: {
    tone: 'ready',
    label: 'Topology ready',
    action: 'Open topology workbench',
    reason: 'The topology package is ready. Query equipment, cables, fibres and evidence.',
  },
  REGISTERED: {
    tone: 'pending',
    label: 'Evidence registered',
    action: 'Build topology',
    reason: 'Five evidence sources passed preflight. Build the topology package next.',
  },
  BUILDING: {
    tone: 'pending',
    label: 'Building',
    action: null,
    reason: 'Parsing tubes, fibres, splices, terminations, optical routes and shared corridors.',
  },
  FAILED: {
    tone: 'error',
    label: 'Build failed',
    action: 'Rebuild topology',
    reason: 'Source files are retained. Check the error, correct the inputs or rebuild.',
  },
  INVALID: {
    tone: 'error',
    label: 'Invalid topology package',
    action: 'Rebuild topology',
    reason: 'Generated files failed compatibility or integrity checks.',
  },
  NOT_CONFIGURED: {
    tone: 'neutral',
    label: 'Not configured',
    action: 'Add evidence',
    reason: 'This job has CAD/GIS results but does not yet have the five topology evidence sources.',
  },
})

export function topologyStatusPresentation(status) {
  return STATUS_PRESENTATIONS[status] || {
    tone: 'neutral',
    label: 'Unknown status',
    action: null,
    reason: 'The service has not returned a confirmed topology status.',
  }
}

export function canOpenTopology(status) {
  return status === 'READY'
}

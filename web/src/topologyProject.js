export const TOPOLOGY_FILE_ROLES = Object.freeze([
  {
    key: 'gis',
    label: 'GIS 八层成果',
    evidence: '空间对象与光缆几何',
    accept: '.zip,.gpkg',
    format: 'ZIP / GPKG',
    extensions: ['.zip', '.gpkg'],
  },
  {
    key: 'routes_optiques',
    label: 'Routes Optiques',
    evidence: '业务纤芯状态与路由',
    accept: '.xlsx',
    format: 'XLSX',
    extensions: ['.xlsx'],
  },
  {
    key: 'plans_de_boite',
    label: 'Plans de Boite',
    evidence: '接头盒熔接与通过关系',
    accept: '.xlsx',
    format: 'XLSX',
    extensions: ['.xlsx'],
  },
  {
    key: 'plan_de_baie',
    label: 'Plan de Baie',
    evidence: '机架、盘位与端接关系',
    accept: '.xlsx',
    format: 'XLSX',
    extensions: ['.xlsx'],
  },
  {
    key: 'synoptique',
    label: 'Synoptique',
    evidence: '设备与光缆主干关系',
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
      errors[role.key] = `请选择 ${role.label}（${role.format}）`
      continue
    }
    if (!role.extensions.includes(extension(file.name))) {
      errors[role.key] = `${role.label} 仅接受 ${role.format}`
      continue
    }
    if (file.size === 0) {
      errors[role.key] = `${role.label} 不能为空文件`
      continue
    }
    const normalized = file.name.toLowerCase()
    const duplicateRole = filenameRoles.get(normalized)
    if (duplicateRole) {
      errors[role.key] = `文件名与 ${duplicateRole} 重复，请确认没有选错角色`
    } else {
      filenameRoles.set(normalized, role.label)
    }
  }

  return { valid: Object.keys(errors).length === 0, errors }
}

const STATUS_PRESENTATIONS = Object.freeze({
  READY: {
    tone: 'ready',
    label: '拓扑可用',
    action: '打开拓扑工作台',
    reason: '拓扑包已生成，可以查询设备、光缆、纤芯与证据。',
  },
  REGISTERED: {
    tone: 'pending',
    label: '资料已登记',
    action: '构建拓扑',
    reason: '五类资料已通过预检，尚未生成拓扑包。',
  },
  BUILDING: {
    tone: 'pending',
    label: '正在构建',
    action: null,
    reason: '正在解析束管、纤芯、熔接、端接、光路与重合走廊。',
  },
  FAILED: {
    tone: 'error',
    label: '构建失败',
    action: '重新构建',
    reason: '源资料仍保留；请查看错误后修正或重新构建。',
  },
  INVALID: {
    tone: 'error',
    label: '拓扑包无效',
    action: '重新构建',
    reason: '已生成文件未通过兼容性或完整性检查。',
  },
  NOT_CONFIGURED: {
    tone: 'neutral',
    label: '尚未配置',
    action: '补充资料',
    reason: '当前任务只有 CAD/GIS 结果，还没有登记五类拓扑证据。',
  },
})

export function topologyStatusPresentation(status) {
  return STATUS_PRESENTATIONS[status] || {
    tone: 'neutral',
    label: '状态未知',
    action: null,
    reason: '服务尚未返回可确认的拓扑状态。',
  }
}

export function canOpenTopology(status) {
  return status === 'READY'
}

/** Pure source-coordinate hit testing for experimental design lines. */

function normalizedRect(rect) {
  const { x1, x2, y1, y2 } = rect || {}
  if (![x1, x2, y1, y2].every(Number.isFinite)) return null
  return { minX: Math.min(x1, x2), maxX: Math.max(x1, x2), minY: Math.min(y1, y2), maxY: Math.max(y1, y2) }
}

function validLine(points) {
  return Array.isArray(points) && points.length >= 2 &&
    points.every((point) => Array.isArray(point) && point.length >= 2 &&
      Number.isFinite(point[0]) && Number.isFinite(point[1])) &&
    points.some((point, index) => index > 0 &&
      (point[0] !== points[index - 1][0] || point[1] !== points[index - 1][1]))
}

function segmentIntersectsRect(a, b, rect) {
  const dx = b[0] - a[0]
  const dy = b[1] - a[1]
  const p = [-dx, dx, -dy, dy]
  const q = [a[0] - rect.minX, rect.maxX - a[0], a[1] - rect.minY, rect.maxY - a[1]]
  let start = 0
  let end = 1
  for (let index = 0; index < 4; index += 1) {
    if (p[index] === 0) {
      if (q[index] < 0) return false
    } else {
      const ratio = q[index] / p[index]
      if (p[index] < 0) start = Math.max(start, ratio)
      else end = Math.min(end, ratio)
      if (start > end) return false
    }
  }
  return true
}

function geometryIntersectsRect(geometry, rect) {
  const lines = geometry?.type === 'LineString' ? [geometry.coordinates]
    : geometry?.type === 'MultiLineString' ? geometry.coordinates : []
  return Array.isArray(lines) && lines.some((points) => validLine(points) &&
    points.slice(1).some((point, index) => segmentIntersectsRect(points[index], point, rect)))
}

export function selectCandidatesInRect(features, rect, previousIds = [], mode = 'replace') {
  if (!['replace', 'add', 'subtract'].includes(mode)) throw new RangeError('selection mode is invalid')
  const box = normalizedRect(rect)
  if (!box) return [...new Set(previousIds)].sort()
  const hits = new Set((Array.isArray(features) ? features : [])
    .filter((feature) => typeof feature?.properties?.candidate_id === 'string' &&
      feature.properties.candidate_id && geometryIntersectsRect(feature.geometry, box))
    .map((feature) => feature.properties.candidate_id))
  const previous = new Set(previousIds)
  if (mode === 'replace') return [...hits].sort()
  if (mode === 'add') return [...new Set([...previous, ...hits])].sort()
  return [...previous].filter((id) => !hits.has(id)).sort()
}

export function screenRectToWorld(rect, viewport, viewBox) {
  if (!viewport?.width || !viewport?.height || !viewBox) throw new RangeError('viewport is invalid')
  return {
    x1: viewBox.x + (rect.x1 - viewport.left) * viewBox.width / viewport.width,
    y1: viewBox.y + (rect.y1 - viewport.top) * viewBox.height / viewport.height,
    x2: viewBox.x + (rect.x2 - viewport.left) * viewBox.width / viewport.width,
    y2: viewBox.y + (rect.y2 - viewport.top) * viewBox.height / viewport.height,
  }
}

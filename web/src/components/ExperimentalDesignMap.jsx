import { useMemo, useRef, useState } from 'react'
import { selectCandidatesInRect } from './experimentalSelection'

const EMPTY_FEATURES = []

function finitePoint(point) {
  return Array.isArray(point) && point.length >= 2 && Number.isFinite(point[0]) && Number.isFinite(point[1])
}

function eachPoint(geometry) {
  if (!geometry) return []
  if (geometry.type === 'Point') return finitePoint(geometry.coordinates) ? [geometry.coordinates] : []
  const lines = geometry.type === 'LineString' ? [geometry.coordinates]
    : geometry.type === 'MultiLineString' || geometry.type === 'Polygon' ? geometry.coordinates
      : geometry.type === 'MultiPolygon' ? geometry.coordinates.flat() : []
  return Array.isArray(lines) ? lines.flat().filter(finitePoint) : []
}

function initialView(features) {
  const points = features.flatMap((feature) => eachPoint(feature.geometry))
  if (!points.length) return { x: -10, y: -10, width: 20, height: 20 }
  let minX = Infinity; let maxX = -Infinity; let minY = Infinity; let maxY = -Infinity
  for (const [x, sourceY] of points) {
    minX = Math.min(minX, x)
    maxX = Math.max(maxX, x)
    minY = Math.min(minY, -sourceY)
    maxY = Math.max(maxY, -sourceY)
  }
  const margin = Math.max(maxX - minX, maxY - minY, 1) * 0.12
  return { x: minX - margin, y: minY - margin, width: maxX - minX + 2 * margin, height: maxY - minY + 2 * margin }
}

function pathFor(geometry) {
  if (!geometry) return ''
  const lines = geometry.type === 'LineString' ? [geometry.coordinates]
    : geometry.type === 'MultiLineString' || geometry.type === 'Polygon' ? geometry.coordinates
      : geometry.type === 'MultiPolygon' ? geometry.coordinates.flat() : []
  if (!Array.isArray(lines)) return ''
  return lines.filter((line) => Array.isArray(line) && line.length >= 2 && line.every(finitePoint))
    .map((line) => `M ${line.map((point) => `${point[0]} ${-point[1]}`).join(' L ')}`).join(' ')
}

function pointerInSvg(svg, event) {
  const matrix = svg.getScreenCTM()
  if (!matrix) return null
  const point = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse())
  return { x: point.x, y: point.y }
}

export default function ExperimentalDesignMap({
  context, proposals, visible, selectedIds, onSelectionChange, spatialStatus,
}) {
  const contextFeatures = context?.features || EMPTY_FEATURES
  const proposalFeatures = proposals?.features || EMPTY_FEATURES
  const bounds = useMemo(() => initialView([...contextFeatures, ...proposalFeatures]), [contextFeatures, proposalFeatures])
  const [view, setView] = useState(bounds)
  const [mode, setMode] = useState('pan')
  const [selectionRect, setSelectionRect] = useState(null)
  const drag = useRef(null)
  const selected = useMemo(() => new Set(selectedIds), [selectedIds])
  const canSelect = visible && typeof onSelectionChange === 'function'

  function zoom(factor) {
    setView((old) => {
      const width = old.width * factor
      const height = old.height * factor
      return { x: old.x + (old.width - width) / 2, y: old.y + (old.height - height) / 2, width, height }
    })
  }

  function pointerDown(event) {
    if (event.button !== 0) return
    const point = pointerInSvg(event.currentTarget, event)
    if (!point) return
    const action = mode === 'select' && canSelect ? 'select' : 'pan'
    drag.current = { action, start: point, current: point,
      mode: event.altKey ? 'subtract' : event.shiftKey ? 'add' : 'replace',
      clientX: event.clientX, clientY: event.clientY,
      lastClientX: event.clientX, lastClientY: event.clientY }
    event.currentTarget.setPointerCapture(event.pointerId)
    if (action === 'select') setSelectionRect({ start: point, end: point })
  }

  function pointerMove(event) {
    const active = drag.current
    if (!active) return
    const point = pointerInSvg(event.currentTarget, event)
    if (!point) return
    if (active.action === 'pan') {
      const matrix = event.currentTarget.getScreenCTM()
      if (matrix) {
        const dx = (event.clientX - active.lastClientX) / matrix.a
        const dy = (event.clientY - active.lastClientY) / matrix.d
        setView((old) => ({ ...old, x: old.x - dx, y: old.y - dy }))
      }
    } else {
      setSelectionRect({ start: active.start, end: point })
    }
    active.current = point
    active.lastClientX = event.clientX
    active.lastClientY = event.clientY
  }

  function pointerUp(event) {
    const active = drag.current
    drag.current = null
    setSelectionRect(null)
    if (!active || active.action !== 'select' || !canSelect) return
    if (Math.hypot(event.clientX - active.clientX, event.clientY - active.clientY) < 4) return
    const end = pointerInSvg(event.currentTarget, event) || active.current
    onSelectionChange(selectCandidatesInRect(proposalFeatures, {
      x1: active.start.x, y1: -active.start.y, x2: end.x, y2: -end.y,
    }, selectedIds, active.mode))
  }

  const rect = selectionRect && {
    x: Math.min(selectionRect.start.x, selectionRect.end.x),
    y: Math.min(selectionRect.start.y, selectionRect.end.y),
    width: Math.abs(selectionRect.end.x - selectionRect.start.x),
    height: Math.abs(selectionRect.end.y - selectionRect.start.y),
  }
  const unit = Math.max(view.width, view.height) / 300
  return <div className="experimental-map-shell">
    <div className="experimental-map-toolbar" role="group" aria-label="实验线路地图工具">
      <button type="button" aria-pressed={mode === 'pan'} onClick={() => setMode('pan')}>平移</button>
      <button type="button" aria-pressed={mode === 'select' && canSelect} disabled={!canSelect} onClick={() => setMode('select')}>框选线路</button>
      <button type="button" aria-label="放大地图" onClick={() => zoom(0.75)}>＋</button>
      <button type="button" aria-label="缩小地图" onClick={() => zoom(1.35)}>－</button>
      <button type="button" onClick={() => setView(bounds)}>复位</button>
    </div>
    <svg className={`experimental-map ${mode === 'select' && canSelect ? 'is-selecting' : ''}`}
      viewBox={`${view.x} ${view.y} ${view.width} ${view.height}`}
      aria-label="既有图层和实验设计线路地图" role="img"
      onPointerDown={pointerDown} onPointerMove={pointerMove}
      onPointerUp={pointerUp} onPointerCancel={() => { drag.current = null; setSelectionRect(null) }}>
      <rect x={view.x} y={view.y} width={view.width} height={view.height} className="experimental-map-backdrop" />
      <g className="experimental-map-context" aria-hidden="true">
        {contextFeatures.map((feature, index) => feature.geometry?.type === 'Point'
          ? finitePoint(feature.geometry.coordinates) && <circle key={`c-${index}`}
            cx={feature.geometry.coordinates[0]} cy={-feature.geometry.coordinates[1]}
            r={unit * (feature.properties?.layer === 'IMB' ? 1.2 : 1.8)}
            className={`experimental-context-${feature.properties?.layer || 'other'}`} />
          : <path key={`c-${index}`} d={pathFor(feature.geometry)}
            strokeWidth={unit * 0.65} className={`experimental-context-${feature.properties?.layer || 'other'}`} />)}
      </g>
      {visible && <g className="experimental-map-proposals" aria-hidden="true">
        {proposalFeatures.map((feature) => <path key={feature.properties?.candidate_id}
          d={pathFor(feature.geometry)} strokeWidth={unit * (selected.has(feature.properties?.candidate_id) ? 2 : 1.2)}
          strokeDasharray={`${unit * 2.5} ${unit * 1.5}`}
          className={selected.has(feature.properties?.candidate_id) ? 'is-selected' : ''} />)}
      </g>}
      {rect && <rect {...rect} className="experimental-selection-rect" strokeWidth={unit * 0.6} />}
    </svg>
    <p className="experimental-map-note">{spatialStatus !== 'GEOREFERENCED'
      ? '相对坐标视图：未验证坐标系，不显示在线底图或米制长度。'
      : '原图坐标视图：背景是既有要素，虚线仅为实验设计建议。'} Shift 追加，Alt 移除。</p>
  </div>
}

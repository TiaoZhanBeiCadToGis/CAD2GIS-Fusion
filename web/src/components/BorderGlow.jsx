import { useEffect, useRef } from 'react'
import './BorderGlow.css'

// React Bits BorderGlow, adapted to preserve native form/button/article semantics.
// Pointer work is coalesced to one frame; no React renders on pointer movement.
export default function BorderGlow({ as: Tag = 'div', children, className = '',
  edgeSensitivity = 30, glowColor = '268 85 80', backgroundColor = '#120F1D',
  borderRadius = 20, glowRadius = 24, glowIntensity = .8, coneSpread = 25,
  colors = ['#c084fc', '#f472b6', '#38bdf8'], fillOpacity = .18, style, ...props }) {
  const ref = useRef(null)
  const frame = useRef(0)
  useEffect(() => () => cancelAnimationFrame(frame.current), [])
  const vars = {}
  const [h = 268, s = 85, l = 80] = glowColor.match(/[\d.]+/g) || []
  ;[100, 60, 50, 40, 30, 20, 10].forEach((opacity, i) => {
    vars[`--glow-color${i ? `-${opacity}` : ''}`] = `hsl(${h} ${s}% ${l}% / ${Math.min(100, opacity * glowIntensity)}%)`
  })
  const positions = ['80% 55%', '69% 34%', '8% 6%', '41% 38%', '86% 85%', '82% 18%', '51% 4%']
  const keys = ['one', 'two', 'three', 'four', 'five', 'six', 'seven']
  const map = [0, 1, 2, 0, 1, 2, 1]
  keys.forEach((key, i) => { vars[`--gradient-${key}`] = `radial-gradient(at ${positions[i]}, ${colors[map[i] % colors.length]} 0px, transparent 50%)` })
  const reset = () => {
    cancelAnimationFrame(frame.current)
    ref.current?.style.setProperty('--edge-proximity', '0')
  }
  const move = event => {
    event.stopPropagation()
    if (event.pointerType === 'touch' || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const { clientX, clientY } = event
    cancelAnimationFrame(frame.current)
    frame.current = requestAnimationFrame(() => {
      const card = ref.current
      if (!card) return
      const rect = card.getBoundingClientRect()
      const dx = clientX - rect.left - rect.width / 2
      const dy = clientY - rect.top - rect.height / 2
      const proximity = Math.min(1, Math.max(Math.abs(dx) / (rect.width / 2), Math.abs(dy) / (rect.height / 2)))
      card.style.setProperty('--edge-proximity', (proximity * 100).toFixed(2))
      card.style.setProperty('--cursor-angle', `${Math.atan2(dy, dx) * 180 / Math.PI + 90}deg`)
    })
  }
  return <Tag {...props} ref={ref} className={`border-glow-card ${className}`} onPointerMove={move} onPointerLeave={reset} onPointerCancel={reset}
    style={{ '--card-bg': backgroundColor, '--edge-sensitivity': edgeSensitivity,
      '--border-radius': `${borderRadius}px`, '--glow-padding': `${glowRadius}px`,
      '--cone-spread': coneSpread, '--fill-opacity': fillOpacity,
      '--gradient-base': `linear-gradient(${colors[0]} 0 100%)`, ...vars, ...style }}>
    {children}<span className="edge-light" aria-hidden="true" />
  </Tag>
}

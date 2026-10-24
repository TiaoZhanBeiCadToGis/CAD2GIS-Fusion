import { useEffect, useLayoutEffect, useRef } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import gsap from 'gsap'

import { DeckContext, useSlideDeck } from './SlideContext'

export function SlideDeck({ ids, className, children }) {
  const location = useLocation()
  const navigate = useNavigate()
  const requested = location.hash.slice(1)
  const activeId = ids.includes(requested) ? requested : ids[0]
  const goTo = id => {
    if (ids.includes(id)) navigate({ pathname: location.pathname, hash: `#${id}` }, { replace: true })
  }
  useEffect(() => {
    const onKey = event => {
      if (document.querySelector('dialog[open]') || event.target.closest('input,textarea,select,[contenteditable=true]') || event.altKey || event.ctrlKey || event.metaKey) return
      const delta = ['ArrowRight', 'PageDown'].includes(event.key) ? 1 : ['ArrowLeft', 'PageUp'].includes(event.key) ? -1 : 0
      const next = ids[ids.indexOf(activeId) + delta]
      if (delta && next && next !== activeId) { event.preventDefault(); goTo(next) }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })
  return <DeckContext.Provider value={{ activeId, goTo, ids }}><main className={`${className} slide-deck`}>{children}</main></DeckContext.Provider>
}

export function Slide({ id, children, ...props }) {
  const { activeId, ids } = useSlideDeck()
  const firstId = ids[0]
  const active = activeId === id
  const element = useRef(null)
  useLayoutEffect(() => {
    if (!active) return
    window.scrollTo({ top: 0, left: 0, behavior: 'instant' })
    // Keep the full overview opening; other slides own their entrance rather
    // than attaching scroll triggers to hidden content.
    const context = gsap.context(() => {
      if (id === firstId || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
      const title = element.current.querySelector('[data-scene-title],.hero-title')
      const cards = element.current.querySelectorAll('[data-scene-card],[data-hero-reveal]')
      const timeline = gsap.timeline({ defaults: { ease: 'power3.inOut' } })
      if (title) timeline.fromTo(title, { y: 38, clipPath: 'inset(0 0 100% 0)' }, { y: 0, clipPath: 'inset(0 0 0% 0)', duration: .85, clearProps: 'transform,clipPath' })
      if (cards.length) timeline.fromTo(cards, { y: 26, opacity: .3 }, { y: 0, opacity: 1, duration: .75, stagger: .07, clearProps: 'transform,opacity' }, title ? .18 : 0)
    }, element)
    return () => context.revert()
  }, [active, id, firstId])
  return <section {...props} id={id} ref={element} data-page-screen hidden={!active} inert={!active} aria-label={id} className={`${props.className || ''} deck-slide`}>{children}</section>
}

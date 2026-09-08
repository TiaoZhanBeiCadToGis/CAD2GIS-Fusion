import { useLayoutEffect } from 'react'
import gsap from 'gsap'


// Each route owns and releases its timelines and triggers. Async results wait for
// their real content; progress polling never restarts the opening sequence.
export default function usePageMotion(selector, ready = true) {
  useLayoutEffect(() => {
    if (!ready) return
    const root = document.querySelector(selector)
    if (!root) return
    const media = gsap.matchMedia()
    let entered = false
    media.add({ motion: '(prefers-reduced-motion: no-preference)', desktop: '(min-width: 900px)' }, context => {
      if (!context.conditions.motion) return
      const q = gsap.utils.selector(root)
      const revisiting = entered
      const intro = revisiting ? [] : q('.opening-sequence')
      entered = true
      const opening = gsap.timeline({ defaults: { ease: 'power4.inOut' } })
      if (intro.length) {
        gsap.set(intro, { autoAlpha: 1 })
        opening.fromTo(q('.opening-word b'), { yPercent: 110, scaleX: .65 }, { yPercent: 0, scaleX: 1, duration: 1.25, stagger: .12 }, 0)
          .fromTo(q('.opening-identity i'), { scaleX: 0 }, { scaleX: 1, duration: 1.35 }, .15)
          .to(q('.opening-identity'), { y: -60, clipPath: 'inset(0 0 100% 0)', duration: .9 }, 1.2)
          .to(q('.opening-shutter-top'), { yPercent: -102, duration: 1.45 }, 1.4)
          .to(q('.opening-shutter-bottom'), { yPercent: 102, duration: 1.45 }, 1.4)
          .set(intro, { autoAlpha: 0 }, 2.9)
      }
      const start = intro.length ? 1.65 : .05
      const title = q('.hero-title .title-line')
      if (title.length && !revisiting) opening.fromTo(title, { yPercent: 112, scaleX: .78, scaleY: 1.22, skewY: 5 },
        { yPercent: 0, scaleX: 1, scaleY: 1, skewY: 0, duration: 1.75, stagger: .16, clearProps: 'transform' }, start)
      const hero = q('[data-hero-reveal]').filter(el => !el.closest('[hidden]'))
      hero.forEach((el, i) => {
        if (!revisiting) opening.fromTo(el, { y: 48, opacity: .2 }, { y: 0, opacity: 1, duration: 1.35, clearProps: 'transform,opacity' }, start + .4 + i * .13)
      })
      // A keyboard/pointer user can operate immediately, including during entry.
      const revealFocused = () => {
        opening.progress(1)
      }
      root.addEventListener('focusin', revealFocused)
      root.addEventListener('pointerdown', revealFocused)
      return () => { root.removeEventListener('focusin', revealFocused); root.removeEventListener('pointerdown', revealFocused) }
    }, root)
    return () => media.revert()
  }, [selector, ready])
}

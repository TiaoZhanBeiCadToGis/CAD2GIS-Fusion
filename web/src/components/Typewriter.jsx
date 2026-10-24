import { useEffect, useState } from 'react'

const phrases = ['READ THE DRAWING', 'REVIEW THE NETWORK', 'DESIGN WITH EVIDENCE']
export default function Typewriter() {
  const [text, setText] = useState(phrases[0])
  useEffect(() => {
    const media = window.matchMedia('(prefers-reduced-motion: reduce)')
    let frame = 0, length = phrases[0].length, deleting = true, timer
    const tick = () => {
      const word = phrases[frame]
      length += deleting ? -1 : 1
      setText(word.slice(0, length))
      let delay = deleting ? 38 : 78
      if (length === 0) { deleting = false; frame = (frame + 1) % phrases.length; delay = 700 }
      else if (length === word.length) { deleting = true; delay = 2000 }
      timer = setTimeout(tick, delay)
    }
    const changed = () => {
      clearTimeout(timer)
      frame = 0; length = phrases[0].length; deleting = true; setText(phrases[0])
      if (!media.matches) timer = setTimeout(tick, 2000)
    }
    changed()
    media.addEventListener('change', changed)
    return () => { clearTimeout(timer); media.removeEventListener('change', changed) }
  }, [])
  return <div className="code-line" data-empty={text.length === 0} aria-label="Read the drawing. Review the network. Design with evidence."><span aria-hidden="true">&lt;</span><code aria-hidden="true">{text}</code><span className="typewriter-cursor" aria-hidden="true" /><span aria-hidden="true">/&gt;</span></div>
}

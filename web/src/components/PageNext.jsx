import { ArrowLeft, ArrowRight } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useSlideDeck } from './SlideContext'

export default function PageNext({ target, to, label, disabled = false, backTarget, backLabel = '返回' }) {
  const deck = useSlideDeck()
  return <nav className="page-next" aria-label="页面切换">
    {backTarget && <button type="button" className="page-last" onClick={() => deck.goTo(backTarget)} aria-label={`LAST ${backLabel}`}><ArrowLeft size={18} /><span>LAST</span></button>}
    {to && !disabled ? <Link to={to} aria-label={`NEXT ${label}`}><span>NEXT</span><ArrowRight size={18} /></Link> :
      (target || to) && <button type="button" disabled={disabled} onClick={() => target && deck.goTo(target)} aria-label={`NEXT ${label}`}><span>NEXT</span><ArrowRight size={18} /></button>}
  </nav>
}

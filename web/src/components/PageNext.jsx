import { ArrowLeft, ArrowRight } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useSlideDeck } from './SlideContext'

export default function PageNext({ target, to, label, disabled = false, backTarget, backLabel = 'Back' }) {
  const deck = useSlideDeck()
  return <nav className="page-next" aria-label="Page navigation">
    {backTarget && <button type="button" className="page-last" onClick={() => deck.goTo(backTarget)} aria-label={`Previous ${backLabel}`}><span className="page-arrow"><ArrowLeft size={19} /></span><span>Previous</span></button>}
    {to && !disabled ? <Link to={to} aria-label={`Next ${label}`}><span>Next</span><span className="page-arrow"><ArrowRight size={19} /></span></Link> :
      (target || to) && <button type="button" disabled={disabled} onClick={() => target && deck.goTo(target)} aria-label={`Next ${label}`}><span>Next</span><span className="page-arrow"><ArrowRight size={19} /></span></button>}
  </nav>
}

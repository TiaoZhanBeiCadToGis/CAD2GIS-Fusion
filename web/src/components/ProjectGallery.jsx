import { useEffect, useMemo, useState } from 'react'
import { ArrowUpRight, Download, FolderOpen, Search, RotateCw } from 'lucide-react'
import { getProjectGallery, openGalleryProject } from '../api'
import { useSlideDeck } from './SlideContext'
import BorderGlow from './BorderGlow'
import './ProjectGallery.css'

function GalleryProject({ item, desktop }) {
  const [launching, setLaunching] = useState(false)
  const [notice, setNotice] = useState('')
  const [failed, setFailed] = useState(false)
  async function launch() {
    if (launching) return
    setLaunching(true); setNotice('Starting QGIS…'); setFailed(false)
    try { const result = await openGalleryProject(item.id); setNotice(result.message) }
    catch (error) { setNotice(error.message); setFailed(true) }
    finally { setLaunching(false) }
  }
  return <BorderGlow as="article" className="gallery-project" backgroundColor="#1b142bed" borderRadius={22}>
    <a className="gallery-image" href={item.preview_url} target="_blank" rel="noreferrer" aria-label={`Enlarge ${item.title}`}>
      <img src={item.preview_url} alt={`${item.title}: actual QGIS map preview`} loading="lazy" />
      <span>Enlarge map<ArrowUpRight size={16} /></span>
    </a>
    <div className="gallery-project-copy">
      <div className="gallery-project-meta"><span>{item.region}</span><span>{item.category}</span></div>
      <h2>{item.title}</h2>
      {item.subtitle && <p className="gallery-subtitle">{item.subtitle}</p>}
      <p className="gallery-description">{item.description}</p>
      <div className="gallery-project-facts"><span>{item.status}</span>{item.crs && <span>{item.crs}</span>}</div>
      {item.phase && <p className="gallery-subtitle">Delivery: {item.phase} · {item.revision?.slice(0, 8)}</p>}
      {item.caveats?.length > 0 && <details className="gallery-caveat"><summary>Project notes</summary>{item.caveats.map(note => <p key={note}>{note}</p>)}</details>}
      <div className="gallery-project-actions">
        {item.review_url && !desktop?.previewOnly && <a href={item.review_url} target="_blank" rel="noreferrer"><ArrowUpRight size={18}/>Review source & map</a>}
        <button type="button" className="primary-action" disabled={launching || !desktop?.available || !item.available} onClick={launch}><FolderOpen size={18}/>{launching ? 'Opening…' : 'Open in QGIS'}</button>
        {item.download_available !== false ? <a href={item.download_url} download><Download size={18}/>Download project</a> : <span>Package unavailable</span>}
      </div>
      {notice && <p className={`gallery-notice ${failed ? 'error' : ''}`} role={failed ? 'alert' : 'status'}>{notice}</p>}
    </div>
  </BorderGlow>
}

export default function ProjectGallery() {
  const { activeId } = useSlideDeck()
  const [catalog, setCatalog] = useState(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [region, setRegion] = useState('All projects')
  const [query, setQuery] = useState('')
  useEffect(() => {
    if (activeId !== 'view') return undefined
    const controller = new AbortController()
    const refresh = () => getProjectGallery(controller.signal).then(data => { setCatalog(data); setError('') })
      .catch(err => { if (err.name !== 'AbortError') setError('The project gallery could not be loaded. Check the local service and try again.') })
    refresh()
    const timer = window.setInterval(refresh, 30000)
    window.addEventListener('focus', refresh)
    return () => { controller.abort(); window.clearInterval(timer); window.removeEventListener('focus', refresh) }
  }, [activeId, retry])
  const items = useMemo(() => (catalog?.items || []).filter(item =>
    (region === 'All projects' || item.region === region) &&
    `${item.title} ${item.subtitle || ''} ${item.description} ${item.category}`.toLowerCase().includes(query.toLowerCase().trim())
  ), [catalog, region, query])
  return <div className="view-gallery">
    <header className="gallery-heading" data-scene-title><div><p>CURRENT DELIVERIES</p><h1>Open the work.</h1></div><p>The latest published drawings, connected to their source evidence and QGIS delivery. Preview the map, review the source, or open the complete project.</p></header>
    <div className="gallery-toolbar">
      <nav aria-label="Filter projects by region">{['All projects','Morocco','Indonesia'].map(value => <button type="button" key={value} aria-pressed={region === value} onClick={() => setRegion(value)}>{value}</button>)}</nav>
      <label className="gallery-search"><Search size={19}/><input type="search" aria-label="Search QGIS projects" placeholder="Find a project" value={query} onChange={e => setQuery(e.target.value)} /></label>
      <button type="button" className="primary-action" onClick={() => setRetry(value => value + 1)}><RotateCw size={17}/>Refresh</button>
    </div>
    {catalog && <div className="gallery-access-note"><FolderOpen size={19}/><p>{catalog.desktop?.available ? 'Open in QGIS starts a separate project window on this computer. Downloads include the project and its local data; extract the ZIP, then open the .qgz file.' : `${catalog.desktop?.reason || 'Desktop launch is available from the locally running FiberWeave website.'} You can still download the complete ZIP, extract it and open the .qgz file in QGIS.`}</p></div>}
    {error ? <div className="gallery-empty" role="alert"><p>{error}</p><button type="button" onClick={() => setRetry(value => value+1)}><RotateCw size={17}/>Retry</button></div>
      : !catalog ? <p className="gallery-empty" role="status">Loading the project library…</p>
      : items.length ? <div className="gallery-grid">{items.map(item => <GalleryProject key={item.id} item={item} desktop={catalog.desktop} />)}</div>
      : <p className="gallery-empty" role="status">No projects match this search.</p>}
  </div>
}

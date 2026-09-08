export default function SceneHeading({ children }) {
  return <div className="scene-heading"><div className="scene-title-mask"><h2 data-scene-title>{children}</h2></div><span className="scene-rule" /></div>
}

export function OpeningSequence() {
  return <div className="opening-sequence" aria-hidden="true">
    <div className="opening-shutter opening-shutter-top" /><div className="opening-shutter opening-shutter-bottom" />
    <div className="opening-identity"><span>FTTH INTELLIGENCE / ENGINEERING WORKSPACE</span><div className="opening-word"><b>FIBER</b><b>WEAVE</b></div><i /><small>从几何，到可追溯的网络。</small></div>
  </div>
}

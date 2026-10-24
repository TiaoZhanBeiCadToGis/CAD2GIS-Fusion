import { Link } from 'react-router-dom'
import { ArrowRight, ArrowUpRight, CodeXml } from 'lucide-react'
import { AppHeader } from '../App'
import { SlideDeck, Slide } from '../components/SlideDeck'
import CadIntake from '../components/CadIntake'
import TopologyProjectWizard from '../components/TopologyProjectWizard'
import Stories from '../components/Stories'
import Typewriter from '../components/Typewriter'
import BorderGlow from '../components/BorderGlow'
import ProjectGallery from '../components/ProjectGallery'

function StageSketch({ stage }) {
  // Workflow illustration, not a fabricated engineering map.
  return <svg viewBox="0 0 300 115" role="img" aria-label={['图纸几何示意', '可查询网络示意', '版本复核示意'][stage]}>
    <g fill="none" stroke="#777380" strokeWidth="1"><path d="M20 74 118 18 278 62 178 108Z" /><path d="M20 65 118 9 278 53 178 99Z" /><path d="M44 63 120 21 252 56 177 86Z" /><path d="m74 49 132 35M108 30l132 35M84 74l76-43m-19 58 76-43" /></g>
    <path d="m80 53 44-23 44 12 35 10-32 18-28-8" fill="none" stroke="#c4a8ff" strokeWidth={stage ? 2 : 1} strokeDasharray={stage ? undefined : '4 3'} />
    {stage > 0 && [[80,53],[124,30],[168,42],[203,52],[171,70],[143,62]].map(([x,y]) => <circle key={x} cx={x} cy={y} r="3.5" fill="#c4a8ff" />)}
    {stage === 2 && <g transform="translate(234 14)"><circle r="14" fill="#292337" /><path d="m-6 0 4 4 8-9" fill="none" stroke="#c4a8ff" strokeWidth="2" /></g>}
  </svg>
}
export default function StartPage() {
  return <SlideDeck className="start-page editorial-site" ids={['overview', 'intake', 'view', 'stories', 'team']}>
    <AppHeader />
    <Slide id="overview" className="editorial-home">
      <div className="home-intro" data-scene-title><h1>可读，可审，<br className="hero-break" />可设计。</h1><p className="home-subtitle">让每一张图纸，接得上下一步工程。</p><p className="home-description">读懂 CAD 的业务含义，查清网络中的问题。<br />让 Agent 协助设计，让每次修订有据可查。</p><Typewriter /><div className="home-actions"><Link className="primary-action" to="/#intake">创建工程任务<ArrowRight size={19} /></Link><Link to="/#stories">查看我们的历程<ArrowUpRight size={17} /></Link></div></div>
      <div className="engineering-stages" aria-label="工程闭环">{[['CAD', '读懂图纸', '符号、文字和空间关系共同构成源图证据。'], ['Programmable QGIS', '查清网络', '把对象组织成可查询、可检查、可编辑的网络。'], ['Mature QGIS', '复核后交付', '比较设计候选，复核每次修订，留下工程版本。']].map(([name, title, text], i) => <BorderGlow as="article" key={name} data-scene-card backgroundColor="#1b142bd9" borderRadius={18}><span className="stage-number">0{i + 1}</span><h2>{name}</h2><StageSketch stage={i} /><h3>{title}</h3><p>{text}</p></BorderGlow>)}</div>
    </Slide>
    <Slide id="intake" className="editorial-intake"><div className="section-heading" data-scene-title><div><p>YOUR ENGINEERING WORKSPACE</p><h1>Start with your source</h1></div><p>从已有资料出发，将转换、检查、修改与复核连成完整流程。</p></div><div className="workflow-columns"><BorderGlow className="workflow-column topology-column" data-scene-card backgroundColor="#1b142be8" borderRadius={20}><header className="workflow-heading"><h2>Build a fibre network</h2></header><p className="workflow-intro">已有 GIS 和竣工资料？把光缆、纤芯、熔接与端接关系连接起来，追踪每一条真实光路。</p><ol className="workflow-path"><li>汇集资料</li><li>建立拓扑</li><li>追踪检查</li><li>导出证据</li></ol><TopologyProjectWizard /></BorderGlow><CadIntake /></div></Slide>
    <Slide id="view" className="editorial-view"><ProjectGallery /></Slide>
    <Slide id="stories" className="editorial-stories"><Stories /></Slide>
    <Slide id="team" className="editorial-team"><p className="section-caption" data-scene-title>THE PEOPLE BEHIND FIBERWEAVE</p><h1 data-scene-title>智绘融通团队</h1><p className="team-statement">让对象有来源，<br />让问题能定位，<br />让修改留下依据。</p><p className="team-description">我们从一张真实工程图纸开始，把转换、审查与设计连成同一套工作流程。系统整理证据、执行检查，Agent 协助解释和规划，工程师决定采用哪一版。</p><div className="team-credits"><div><span>设计与开发</span><strong>Rongbo Zhao</strong><a href="https://github.com/RowanZhao07" target="_blank" rel="noreferrer"><CodeXml size={19} />RowanZhao07<ArrowUpRight size={16} /></a></div><div><span>团队仓库</span><strong>CAD2GIS-Fusion</strong><a href="https://github.com/TiaoZhanBeiCadToGis/CAD2GIS-Fusion" target="_blank" rel="noreferrer">TiaoZhanBeiCadToGis<ArrowUpRight size={16} /></a></div></div><div className="opensource-note"><h2>走向开源，保持可验证。</h2><p>开源版本正在整理。团队仓库与开发者主页提供代码和发布动态。</p><a href="https://github.com/TiaoZhanBeiCadToGis/CAD2GIS-Fusion" target="_blank" rel="noreferrer">项目仓库<ArrowUpRight size={18} /></a></div><footer className="team-bottom"><a href="https://github.com/TiaoZhanBeiCadToGis" target="_blank" rel="noreferrer">Contact us — TiaoZhanBeiCadToGis<ArrowUpRight size={18} /></a><Link to="/#intake">创建工程任务<ArrowRight size={18} /></Link></footer></Slide>
  </SlideDeck>
}

import { useRef, useState } from 'react'
import { ArrowLeft, ArrowRight, ArrowUpRight } from 'lucide-react'
import { Link } from 'react-router-dom'
import '@fontsource/noto-serif-sc/400.css'
import './Stories.css'

const media = '/media/stories/'
// Milestones use version and acceptance records; screenshot dates stay explicit.
// All figures are unchanged copies of local experiment or acceptance images.
const chapters = [
  {
    id: 'drawings', date: '2026.07', name: '读图', title: '图纸里，不只有线',
    lead: '起点是两张真实通信工程图。符号、编号、尺寸与连接关系，都是工程信息的一部分。',
    pain: '一张 CAD 同时容纳线路、图例、原理图和说明。把它们一并导出，地图有了，哪些才是真实资产却还没说清。',
    action: '从组委会图纸入手，先打通 DWG 读取，再把实体、标注和来源一起保留下来。先读懂一张图，再讨论怎样转换。',
    choice: '保留原始图纸。符号有歧义、文字缺失时，留下可回查的对象，不凭外观补造工程事实。',
    evidence: '7 月 8 日纳入赛题工程资料，7 月 23 日打通 ODA 与转换流水线。',
    record: '项目版本记录，2026-07-08、2026-07-23。',
    images: [{ file: 'cad-indonesia.png', label: '原图回放', width: 1500, height: 1050, alt: '印尼通信 CAD 局部，包含杆位、箱体编号、住户和尺寸标注', caption: '印尼工程原图局部，DXF 实体回放。2026 年 10 月 23 日同源转换实验。' }],
  },
  {
    id: 'meaning', date: '2026.08', name: '识义', title: '把符号还给工程',
    lead: '从“导出了多少图元”，转向“能否认出设备、读出编号、接上关系”。',
    pain: '几何可以保留下来，编号却未必直接可读；图例也可能混进资产。工程师仍要重新整理，才能继续工作。',
    action: '把图元组织成站点、箱体、杆路、建筑、光缆、承载和服务区等八层对象，分别呈现光缆与吊线，连同编号和来源交付。',
    choice: '编号可读、分类正确、关系有据，分别检查。每个业务对象保留源图身份，能够回到原文核对。',
    evidence: '印尼局部的 6 个箱体编号均可辨认，光缆与承载分别显示。',
    record: '8 月 16 日语义交付版本；配图来自 10 月 23 日转换验收记录。',
    images: [
      { file: 'fiberweave-indonesia.png', label: 'FiberWeave', width: 1500, height: 1050, alt: 'FiberWeave 转换后可读的箱体编号、杆位与住户标识，光缆和承载采用不同样式', caption: 'FiberWeave 的 QGIS 交付局部。2026 年 10 月 23 日转换验收。' },
    ],
  },
  {
    id: 'network', date: '2026.09', name: '成网', title: '让一条线接上网络',
    lead: '地图回答“在哪里”；网络还要回答“接到哪里、用了哪根纤”。',
    pain: '两条线看上去相交，并不代表已经接续。共用一段路由的多根光缆，也不能被当成同一个对象。',
    action: '接入缆段、纤芯、接续与端接记录，沿光路追踪；把业务使用和物理连接分成两本账，逐对象查看依据与问题。',
    choice: '同路由的光缆保持各自身份。未知容量继续标为未知，不把空字段算作可用资源。',
    evidence: '真实工程的拓扑树、束管纤芯矩阵与容量账本，在同一工作台联动。',
    record: '9 月 27 日加入 Web 光纤拓扑工作台与 QGIS 拓扑浏览。配图为后续版本的真实工程界面。',
    images: [{ file: 'network-topology.png', label: '真实工程拓扑', width: 1440, height: 1000, alt: 'EJA01-MRJ01 工程拓扑工作台，左侧拓扑树、中间缆段与纤芯矩阵、右侧容量账本', caption: 'EJA01-MRJ01 真实工程，光纤拓扑工作台。2026 年 10 月 24 日浏览器验收截图。' }],
  },
  {
    id: 'design', date: '2026.10.12', name: '设计', title: '设计，先有可退回的版本',
    lead: '让转换成果成为设计的起点，让每次修改都有比较和撤回的余地。',
    pain: '直接在成果上改图，容易混淆原始依据与设计假设。方案看起来更完整，却难以解释为什么这样改。',
    action: '从当前工程生成候选，先看影响、再记录采纳依据，形成独立草案。把原始成果、工作副本和待交付版本分开管理。',
    choice: '候选服务关系与施工路线分开。缺少可施工道路、权属或审批资料时，明确列出设计还需要哪些依据。',
    evidence: '设计工作台从范围确认进入候选审阅和版本创建，复核人及决策依据随版本留存。',
    record: '10 月 12 日 QGIS 工程设计工作台版本及试用记录。当前网页截图展示设计前的问题清单。',
    images: [{ file: 'design-workspace.png', label: '设计工作台', width: 1440, height: 1000, alt: '真实摩洛哥任务的辅助设计工作台，展示待确认接入范围和版本创建流程', caption: '摩洛哥任务的设计工作台，尚未创建新设计版本的状态。2026 年 10 月 24 日浏览器验收截图。' }],
  },
  {
    id: 'agent', date: '2026.10.21', name: '协作', title: '让 Agent 对证据作答',
    lead: '一句“这里有问题”不够。解释需要指向具体对象，建议需要说明依据。',
    pain: '规则清单里同时有错误、资料缺口和未检查项。只给一个总分，工程师仍不知道先看哪里、该补什么。',
    action: '让 Agent 调用审查、定位和原图证据工具，解释原因、列出补证清单，再提出修改建议。自然语言与工程对象建立对应。',
    choice: 'Agent 辅助解释与规划；工程师掌握修改批准权。规则结果、模型建议和人工判断分别留痕。',
    evidence: '10 月 23 日真实 DeepSeek 验收已串起解释、定位、证据查询、修订建议与当前场景复核。',
    record: '10 月 21 日本地工具链集成记录，10 月 23 日原图证据闭环验收。模型不具有批准权限。',
    images: [{ file: 'engineering-review.png', label: '审查结果与证据缺口', width: 1440, height: 1000, alt: '真实摩洛哥任务的审查工作台，分别显示通过、资料不足、错误与人工复核进度', caption: '摩洛哥任务的工程审查界面。图中展示规则结果，不是模型对话。2026 年 10 月 24 日浏览器验收截图。' }],
  },
  {
    id: 'review', date: '2026.10.23', name: '复核', title: '改过的地方，再查一遍',
    lead: '印尼的一户用户，把“转换—审查—设计”真正连成了闭环。',
    pain: '用户 151 在箱体小区内，却落在上级服务区外。是点画偏了、归属错了，还是两级边界本来就有矛盾？',
    action: '回放原图确认点位未偏移，保留原有箱体归属，把冲突定位到两级边界；在独立场景预览边界修订，然后重新审查。',
    choice: '该场景的服务区检查由未通过变为通过。原图矛盾与其他问题继续保留，工程师能看到已解决和仍需补证的部分。',
    evidence: '同一用户、同一原图、独立修订场景。修改前有证据，修改后有复核记录。',
    record: '10 月 23 日印尼 TOP-004 原生 QGIS 验收。源点偏移为 0；修订不移动用户、不更换关联箱体。',
    images: [
      { file: 'boundary-source.png', label: '冲突位置的原图', width: 1400, height: 980, alt: '印尼原图回放，用户151及其箱体小区边界可见，用于核验服务区冲突', caption: '印尼用户 151 所在区域，原始 DXF 实体回放。2026 年 10 月 23 日原生 QGIS 验收。' },
      { file: 'evidence-panel.png', label: 'QGIS 证据面板', width: 1050, height: 800, alt: '原生QGIS证据面板，包含原图回放、长度证据、服务区问题解释和边界修订预览入口', caption: '同次验收的 QGIS 原图证据面板。原图、来源对象和修订入口在一起保留。' },
    ],
  },
  {
    id: 'delivery', date: '2026.10.29', name: '交付', title: '让成果接得上下一步',
    lead: '五张真实图纸，一条连续流程。原图、配准、版本和交付，在同一工作台衔接。',
    pain: '能转换只是起点。修改控制点以后，预览是否更新、正在采用哪个版本、下载的是哪份工程，都需要清楚可见。',
    action: '串联原件绑定、八层证据、独立检查点、几何预览和 QGIS 重载；比较后采用版本，下载随选择切换，也能恢复父版。',
    choice: '原件和父版保持不变。每次采用记录来源与修订号；网站与插件共享转换核心和审阅接口。',
    evidence: '摩洛哥 1 张、印尼 4 张完成转换；10 份原图与业务 QGIS 工程通过重载。Lamteh 主图的插件与批处理结果，八层属性和几何一致。',
    record: 'FiberWeave 1.4.0 本地验收，2026 年 10 月 28—29 日。Python 全量执行及复测：4,426 通过、20 跳过；网页测试 30 项通过。配准流程使用标明来源的构造点验证接口，不作为实测精度结论。',
    images: [{ file: 'delivery-workspace.jpg', label: '原图与交付工作台', width: 1265, height: 777, alt: 'Lamteh 主图的原图与实际 GIS 并排审阅，上方显示原件绑定、八层证据、配准和当前交付状态', caption: 'Lamteh 主图，FiberWeave 1.4.0 实际工作台。2026 年 10 月 29 日浏览器验收截图。' }],
  },
]

function ChapterFigure({ chapter }) {
  const [imageIndex, setImageIndex] = useState(0)
  const current = chapter.images[imageIndex]
  return <figure className="fw-story-figure">
    <a className="fw-story-image" href={`${media}${current.file}`} target="_blank" rel="noreferrer" aria-label={`查看完整图片：${current.label}`}>
      <img src={`${media}${current.file}`} alt={current.alt} width={current.width} height={current.height} decoding="async" />
      <span>查看原尺寸<ArrowUpRight size={16} aria-hidden="true" /></span>
    </a>
    {chapter.images.length > 1 && <div className="fw-story-image-options" aria-label="切换实测图片">{chapter.images.map((item, i) => <button type="button" key={item.file} aria-pressed={i === imageIndex} onClick={() => setImageIndex(i)}>{item.label}</button>)}</div>}
    <figcaption>{current.caption}</figcaption>
  </figure>
}

export default function Stories() {
  const [index, setIndex] = useState(0)
  const titleRef = useRef(null)
  const chapter = chapters[index]
  const goTo = next => {
    setIndex(next)
    titleRef.current?.focus({ preventScroll: true })
    titleRef.current?.scrollIntoView({ behavior: 'instant', block: 'start' })
  }
  return <div className="fw-stories" lang="zh-CN">
    <header className="fw-stories-intro"><h1>从一张图纸，到工程闭环</h1><p>从七月出发，沿着真实问题一步步走：<br />让图纸可读，让网络可审，让成果可继续设计。</p></header>
    <nav className="fw-story-chapters" aria-label="项目历程章节">{chapters.map((item, i) => <button type="button" key={item.id} onClick={() => goTo(i)} aria-current={i === index ? 'step' : undefined} aria-controls="fw-story-content"><span>{item.name}</span><time>{item.date}</time></button>)}</nav>
    <article id="fw-story-content" className="fw-story-content" aria-labelledby="fw-story-title">
      <header className="fw-story-heading"><h2 id="fw-story-title" ref={titleRef} tabIndex={-1}>{chapter.title}</h2><p>{chapter.lead}</p></header>
      <div className="fw-story-spread" key={chapter.id}><ChapterFigure chapter={chapter} /><div className="fw-story-notes"><section><h3>遇到的问题</h3><p>{chapter.pain}</p></section><section><h3>我们的改变</h3><p>{chapter.action}</p></section><section className="fw-story-choice"><h3>留下的取舍</h3><p>{chapter.choice}</p></section></div></div>
      <div className="fw-story-proof"><p>{chapter.evidence}</p><details><summary>查看本章依据</summary><p>{chapter.record}</p><p>图片来自本项目的转换实验与验收记录。里程碑按版本记录标注，配图日期见图注。</p></details></div>
      <footer className="fw-story-pagination"><button type="button" disabled={index === 0} onClick={() => goTo(index - 1)}><ArrowLeft size={18} aria-hidden="true" />上一章</button><span aria-live="polite">第 {index + 1} 章 / 共 {chapters.length} 章</span>{index < chapters.length - 1 ? <button type="button" onClick={() => goTo(index + 1)}>下一章<ArrowRight size={18} aria-hidden="true" /></button> : <Link to="/#intake">创建工程<ArrowRight size={18} aria-hidden="true" /></Link>}</footer>
    </article>
  </div>
}

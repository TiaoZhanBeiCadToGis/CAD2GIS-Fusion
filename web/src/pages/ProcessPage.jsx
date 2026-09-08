import { useEffect, useMemo, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import { AlertTriangle, ArrowRight, Check, Clock3, Cpu, FileCode2, LoaderCircle, ScrollText, ShieldCheck } from 'lucide-react'
import { AppHeader } from '../App'
import PageNext from '../components/PageNext'
import BorderGlow from '../components/BorderGlow'
import SceneHeading from '../components/SceneHeading'
import usePageMotion from '../components/usePageMotion'
import { SlideDeck, Slide } from '../components/SlideDeck'
import { getJob, cancelJob } from '../api'

const stages = [
  [8, '解析 CAD', '读取图层、块、文字、表格与原始 HANDLE'],
  [24, '分离图纸区域', '区分物理图、原理图、图例、表格与图框'],
  [41, '语义映射', '以图纸证据映射八个通信业务图层'],
  [66, '拓扑重建', '处理端点、支路、设备挂接和确定性微小间隙'],
  [83, '坐标与字段', '仅应用明确 CRS 和有来源的项目字段'],
  [93, '写入 GIS', '生成 GeoPackage / Shapefile / GeoJSON'],
  [98, '质量与审计', '输出健康检查、复核队列和证据报告'],
]

function timeLabel(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return '计算中'
  if (seconds < 60) return `约 ${Math.max(1, Math.round(seconds))} 秒`
  return `约 ${Math.ceil(seconds / 60)} 分钟`
}

function ProcessPage() {
  usePageMotion('.process-page')
  const { jobId } = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const [job, setJob] = useState(location.state?.initialJob || null)
  const [requestError, setRequestError] = useState('')

  useEffect(() => {
    let cancelled = false
    let timer
    const poll = async () => {
      try {
        const snapshot = await getJob(jobId)
        if (cancelled) return
        setJob(snapshot)
        setRequestError('')
        if (!['completed', 'failed', 'cancelled'].includes(snapshot.status)) {
          timer = window.setTimeout(poll, 1100)
        }
      } catch (error) {
        if (cancelled) return
        setRequestError(error.message)
        timer = window.setTimeout(poll, 2500)
      }
    }
    poll()
    return () => { cancelled = true; window.clearTimeout(timer) }
  }, [jobId])

  const eta = useMemo(() => {
    if (!job || job.status === 'queued' || job.progress < 8) return '等待可用样本'
    if (job.status === 'completed') return '已完成'
    if (['failed', 'cancelled'].includes(job.status)) return '已停止'
    const elapsed = Number(job.elapsed_seconds || 0)
    return timeLabel((elapsed / Math.max(job.progress, 1)) * (100 - job.progress))
  }, [job])

  const statusLabel = ({ queued: '队列中', running: '处理中', completed: '已完成', failed: '失败', cancelled: '已取消' })[job?.status] || '连接中'
  const rulesFallback = job?.result?.stats?.llm_context?.status === 'rules_fallback' || job?.logs?.some(row => row.message.includes('已自动改用既有规则'))

  return (
    <SlideDeck className="process-page" ids={['process-overview', 'process-details']}>
      <AppHeader current={2} minimal />
      <div className="process-shell">
        <Slide id="process-overview" data-page-screen data-first-screen>
        <div className="process-heading">
          <div><span className="page-kicker">SEMANTIC RECONSTRUCTION</span><h1 className="hero-title"><span className="title-mask"><span className="title-line">{job?.status === 'completed' ? <>图纸已转换，<br />进入结果复核。</> : ['failed', 'cancelled'].includes(job?.status) ? <>转换已停止，<br />运行记录已保留。</> : <>正在把图纸<br />重建为网络。</>}</span></span></h1></div>
          <div className={`job-state ${job?.status || 'loading'}`}><i />{statusLabel}</div>
        </div>

        <div className="process-layout" data-hero-reveal>
          <section className="process-visual-card">
            <div className="pipeline-graphic" data-parallax aria-hidden="true"><span>CAD</span><i /><span>SEMANTIC</span><i /><span>GIS</span></div>
            <p className="pipeline-caption">流程示意 · 实际状态以服务端日志为准</p>
            {job?.status === 'running' && <div className="scan-band" />}
            <div className="visual-label"><span>PIPELINE STATUS</span><b>{job?.message || '正在连接转换服务'}</b></div>
            <div className="coordinate-readout">SOURCE EVIDENCE / HANDLE / TOPOLOGY</div>
          </section>

          <section className="progress-card">
            <div className="job-file">
              <FileCode2 size={18} />
              <p><b>{job?.input_name || jobId}</b><span>{job?.profile || 'auto'} profile · {job?.output_format || 'gpkg'}</span></p>
              <code>{jobId?.slice(-8)}</code>
            </div>

            <div className="progress-number"><strong>{job?.progress ?? 0}</strong><span>%</span></div>
            <div className="real-progress"><i style={{ width: `${job?.progress ?? 0}%` }} /></div>
            <div className="progress-facts">
              <p><Clock3 size={14} /><span><small>阶段粗估剩余 · 仅供参考</small><b>{eta}</b></span></p>
              <p><Cpu size={14} /><span><small>推理模式</small><b>{rulesFallback ? '模型不可用 · 已回退规则' : job?.enable_llm ? `规则 + ${job.llm_provider === 'api' ? 'API' : '本地'}证据核验（模型可用时）` : '纯规则 / 离线'}</b></span></p>
            </div>

            {['queued','running'].includes(job?.status) && <button type="button" onClick={() => cancelJob(jobId).then(setJob).catch(e => setRequestError(e.message))}>取消转换（当前阶段结束后停止）</button>}
            {job?.status === 'completed' && (
              <button className="result-button" onClick={() => navigate(`/result/${jobId}`, { state: { job } })}>查看转换结果 <ArrowRight size={17} /></button>
            )}
            {['failed', 'cancelled'].includes(job?.status) && (
              <div className="job-failed"><AlertTriangle size={17} /><p><b>转换没有完成</b><span>{job.error || job.message}</span></p></div>
            )}
            {requestError && <div className="connection-warning"><AlertTriangle size={14} /> {requestError}，正在重连。</div>}
          </section>
        </div>

        <PageNext target="process-details" label="阶段与运行记录" />
        </Slide>
        <Slide id="process-details" data-page-screen data-second-screen data-motion-scene>
        <SceneHeading>Inside the pipeline</SceneHeading>
        <div className="process-detail-grid">
          <BorderGlow as="section" className="stage-card" data-scene-card>
            <div className="card-title"><ShieldCheck size={16} /><span>流水线阶段概览</span><small>按服务端进度区间汇总</small></div>
            <div className="stage-list">
              {stages.map(([threshold, title, detail], index) => {
                const done = (job?.progress || 0) >= (stages[index + 1]?.[0] || 100) || job?.status === 'completed'
                const active = job?.status === 'running' && !done && (job?.progress || 0) >= threshold
                return (
                  <div className={`${done ? 'done' : ''} ${active ? 'active' : ''}`} key={title}>
                    <span>{done ? <Check size={12} /> : active ? <LoaderCircle size={12} /> : String(index + 1).padStart(2, '0')}</span>
                    <p><b>{title}</b><small>{detail}</small></p>
                  </div>
                )
              })}
            </div>
          </BorderGlow>

          <BorderGlow as="section" className="log-card" data-scene-card>
            <div className="card-title"><ScrollText size={16} /><span>运行记录</span><small>{job?.logs?.length || 0} EVENTS</small></div>
            <div className="log-stream">
              {(job?.logs || []).map((row, index) => (
                <div key={`${row.at}-${index}`}><time>{new Date(row.at).toLocaleTimeString('zh-CN', { hour12: false })}</time><p>{row.message}</p></div>
              ))}
              {!job?.logs?.length && <div><time>--:--:--</time><p>等待服务端事件…</p></div>}
            </div>
          </BorderGlow>
        </div>

        <div className="process-footnote">
          <p><ShieldCheck size={14} /> 自动接受不等于人工准确性验证；所有候选项会进入结果页的审计边界。</p>
          {['failed', 'cancelled'].includes(job?.status) && <Link to="/">返回入口重新配置 <ArrowRight size={14} /></Link>}
        </div>
        <PageNext to={['failed', 'cancelled'].includes(job?.status) ? '/' : `/result/${jobId}`} disabled={!['completed', 'failed', 'cancelled'].includes(job?.status)} label={['failed', 'cancelled'].includes(job?.status) ? '重新配置转换' : job?.status === 'completed' ? '查看转换结果' : '完成后查看结果'} backTarget="process-overview" backLabel="转换进度" />
        </Slide>
      </div>
    </SlideDeck>
  )
}

export default ProcessPage

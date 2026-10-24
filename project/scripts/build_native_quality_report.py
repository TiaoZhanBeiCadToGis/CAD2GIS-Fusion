"""Human-readable quality matrix and figures from actual native outputs."""
import json,csv,html,hashlib
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.image as mpimg
from matplotlib.font_manager import FontProperties
ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'outputs/conversion-quality-20261023'
FONT=FontProperties(fname='C:/Windows/Fonts/msyh.ttc')
BOLD=FontProperties(fname='C:/Windows/Fonts/msyhbd.ttc')
METHODS=['sky','zero2','studio','mola','fiberweave']
NAMES=['CAD To GIS Convert','02CadGis','CAD to GIS Studio','Mola CAD2GIS','FiberWeave']
VERSIONS=['1.5.1','4.2.0','1.0.0','0.8.0','当前工作区']

def main():
    scores=json.loads((OUT/'quality-metrics.json').read_text(encoding='utf8'))['results']
    projects=json.loads((OUT/'native-projects.json').read_text(encoding='utf8'))
    by={(r['sample'],r['method']):r for r in scores}
    # Reconcile view-only label counts after a Morocco viewport refinement.
    for p in projects:
        by[p['sample'],p['method']]['detail_visible_labels']=len(p['visible_labels'])
    data=[]
    data.append(['原图箱体编号直接可读\n印尼同一局部，6 个编号']+[f"{len(by['Indonesia',m]['detail_readable_box_ids'])}/6" for m in METHODS])
    data.append(['图例/示意对象混入主图\n已核实的混入数，越少越好']+[(f"≥{sum(by[s,m]['nonphysical_confirmed_present'] for s in ['Indonesia','Morocco'])}/23" if m in METHODS[:3] else '0/3（仅印尼）' if m=='mola' else '0/23') for m in METHODS])
    data.append(['摩洛哥自动按原图定位\n是否使用 DWG 内嵌 GEODATA','未自动应用','未自动应用','本次未应用\n可手工配置','未产出业务成果','自动应用'])
    data.append(['住户能查到所属箱体\n印尼，关联字段有效率','未生成关系','未生成关系','未生成关系','0%（0/682）','100%（682/682）'])
    data.append(['光缆能查到两端设施\n印尼，两端引用均有效','未生成关系','未生成关系','未生成关系','0%（0/179）','100%（43/43）'])
    data.append(['吊线误放进业务光缆层\n印尼，越少越好','未生成业务类型','未生成业务类型','未生成业务类型','40 条','0 条'])
    data.append(['通信类型及实体/示意区分\n冻结人工样本判定通过率','按 CAD 图层输出','按 CAD 图层输出','按 CAD 图层输出','72.2%（39/54）\n仅印尼','99.2%（123/124）\n两图合计'])
    # Assert headline business values against the fresh measured files.
    for m in ['mola','fiberweave']:
        r=by['Indonesia',m]
        assert r['home_box_link_total']==682
        assert r['home_box_link_valid']==(682 if m=='fiberweave' else 0)
        assert r['cable_end_links_total']==(43 if m=='fiberweave' else 179)
        assert r['cable_end_links_valid']==(43 if m=='fiberweave' else 0)
        assert r['sling_wrongly_optical']==(0 if m=='fiberweave' else 40)
    assert sum(by[s,'fiberweave']['manual_semantic_correct'] for s in ['Indonesia','Morocco'])==123
    with (OUT/'comparison-table.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f);w.writerow(['质量指标']+NAMES);w.writerows(data)
    fig,ax=plt.subplots(figsize=(19,9.2));fig.patch.set_facecolor('white');ax.axis('off')
    table=ax.table(cellText=data,colLabels=['转换质量指标']+NAMES,colWidths=[.24,.15,.14,.16,.15,.16],cellLoc='center',bbox=[0,.03,1,.90])
    for (r,c),cell in table.get_celld().items():
        cell.set_edgecolor('#d6dee7');cell.set_linewidth(.7)
        cell.get_text().set_fontproperties(BOLD if r==0 or c==0 else FONT)
        cell.get_text().set_fontsize(11 if c else 12)
        if r==0:cell.set_facecolor('#18384a');cell.get_text().set_color('white')
        elif c==5:cell.set_facecolor('#e3f4eb');cell.get_text().set_color('#14583d')
        else:cell.set_facecolor('#f3f6f8' if r%2 else 'white')
    ax.set_title('同源实跑：看得清、分得对、接得上',fontproperties=BOLD,fontsize=23,loc='left',pad=16)
    fig.text(.06,.025,'原生样式和默认标注；两张开发图纸。关系有效率是字段引用检查；≥ 表示已证实的混入下限。无跨任务总分。',fontproperties=FONT,fontsize=11,color='#526272')
    fig.savefig(OUT/'figure-00-quality-table.png',dpi=180,bbox_inches='tight');plt.close(fig)
    subtitles={
      'source':'原图回放｜ODA 解码 DXF，保留 CAD 几何与文字',
      'sky':'默认样式｜文字成点，面填充遮挡',
      'zero2':'默认样式｜线形保留，未自动标注编号',
      'studio':'直接加载 GPKG｜未自动形成通信语义',
      'mola':'原生业务样式｜有住户/杆号，箱号与关系仍有缺口',
      'fiberweave':'原生交付样式｜设施编号、分类与业务网络'}
    for i,sample in enumerate(['Indonesia','Morocco'],1):
        fig,axes=plt.subplots(2,3,figsize=(21,14.8));fig.patch.set_facecolor('white')
        for j,(ax,m) in enumerate(zip(axes.flat,['source']+METHODS)):
            file=OUT/'maps'/f'{sample}-{m}-detail.png'
            if file.exists():ax.imshow(mpimg.imread(file),interpolation='none')
            else:
                ax.set_facecolor('#f3f4f6');ax.text(.5,.56,'未生成业务交付成果',ha='center',transform=ax.transAxes,fontproperties=BOLD,fontsize=21,color='#8a4536')
                ax.text(.5,.43,'自动接入在 CRS 候选选择处失败\n保留失败记录，不用源快照冒充结果',ha='center',transform=ax.transAxes,fontproperties=FONT,fontsize=14,color='#526272')
            title='原始 CAD 图纸' if m=='source' else NAMES[METHODS.index(m)]
            ax.set_title(f'({chr(97+j)}) {title}',fontproperties=BOLD,fontsize=17,loc='left',pad=12)
            ax.set_xticks([]);ax.set_yticks([])
            for sp in ax.spines.values():sp.set_edgecolor('#c4cdd6');sp.set_linewidth(.8)
            ax.text(0,-.065,subtitles[m] if file.exists() else 'Mola CAD2GIS｜摩洛哥失败记录',transform=ax.transAxes,fontproperties=FONT,fontsize=11,color='#3e4d5c')
        sample_cn='印尼：FDT-02 周边同一物理局部' if sample=='Indonesia' else '摩洛哥：Al Baraka TR2 物理网络'
        fig.suptitle(sample_cn+' · 原生转换结果比较',fontproperties=BOLD,fontsize=25,x=.04,ha='left',y=.985)
        note='相同原图、同一局部范围。转换结果保留原生颜色、符号和标注；离线图统一不加载网络底图。'
        if sample=='Morocco':note+=' FiberWeave 按源 GEODATA 旋转落位；其他结果保持本地 CAD 方向。'
        fig.text(.04,.025,note,fontproperties=FONT,fontsize=12,color='#526272',wrap=True)
        fig.subplots_adjust(left=.04,right=.985,bottom=.09,top=.93,wspace=.08,hspace=.20)
        fig.savefig(OUT/f'figure-0{i}-{sample.lower()}-native.png',dpi=180);plt.close(fig)
    matrix='<table><thead><tr>'+''.join('<th>'+html.escape(v)+'</th>' for v in ['质量指标']+NAMES)+'</tr></thead><tbody>'
    matrix+=''.join('<tr>'+''.join('<td>'+html.escape(v).replace('\n','<br>')+'</td>' for v in row)+'</tr>' for row in data)+'</tbody></table>'
    image_tag=lambda path,alt:f'<a class="zoom" href="{path}"><img src="{path}" alt="{html.escape(alt)}" loading="lazy"></a>'
    panels=''
    for i,sample in enumerate(['Indonesia','Morocco'],1):
        panels+=f'<section id="{sample}"><h2>{"印尼" if sample=="Indonesia" else "摩洛哥"}：原图与五种方法</h2>'+image_tag(f'figure-0{i}-{sample.lower()}-native.png',sample)+'<div class="projects">'
        for m,n in zip(METHODS,NAMES):
            if sample=='Morocco' and m=='mola':panels+=f'<span>{n}：业务输出失败</span>';continue
            panels+=f'<span>{n}：<a href="projects/{sample}-{m}-full.qgz">完整 QGIS 工程</a> / <a href="projects/{sample}-{m}-detail.qgz">局部工程</a></span>'
        panels+='</div></section>'
    shots=''
    for p in sorted((OUT/'screenshots').glob('*.png')):
        shots+=f'<article><h3>{html.escape(p.stem)}</h3>'+image_tag('screenshots/'+p.name,p.stem)+'</article>'
    body=f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>FiberWeave 同源转换质量实跑</title>
<style>body{{margin:0;background:#eef2f5;color:#172d3a;font:16px/1.65 'Microsoft YaHei',sans-serif}}main{{max-width:1450px;margin:auto;padding:32px}}header,section{{background:white;border:1px solid #d9e2e8;border-radius:12px;padding:28px;margin-bottom:24px}}h1{{font-size:32px;margin:6px 0}}h2{{font-size:24px;margin:0 0 18px}}h3{{font-size:15px}}.eyebrow{{letter-spacing:2px;color:#2c7564}}.lead{{font-size:19px;max-width:1100px}}.muted{{color:#5c6e7d;font-size:14px}}nav a{{display:inline-block;margin:12px 20px 0 0}}a{{color:#075d92}}table{{border-collapse:collapse;width:100%;font-size:14px;line-height:1.5}}th,td{{border:1px solid #d8e1e7;padding:14px;text-align:center}}th{{background:#18384a;color:white}}td:first-child{{text-align:left;width:23%;font-weight:600}}td:last-child{{background:#e6f4ed;color:#14583d;font-weight:600}}.scroll{{overflow:auto}}img{{display:block;width:100%;height:auto}}.projects{{display:flex;flex-wrap:wrap;gap:10px 24px;margin-top:20px;font-size:14px}}.shots{{display:grid;grid-template-columns:1fr 1fr;gap:20px}}article{{border:1px solid #d8e1e7;padding:12px}}details{{margin-top:18px}}summary{{cursor:pointer;font-weight:bold}}.note{{border-left:4px solid #cc8a44;padding:14px 20px;background:#fffbf4}}dialog{{max-width:96vw;max-height:94vh;border:0;padding:8px}}dialog img{{width:auto;max-width:92vw;max-height:88vh;object-fit:contain}}dialog button{{float:right}}@media(max-width:800px){{main{{padding:12px}}header,section{{padding:18px}}.shots{{grid-template-columns:1fr}}h1{{font-size:25px}}}}</style>
<main><header><div class="eyebrow">2026.10.23 · SAME-SOURCE NATIVE OUTPUTS</div><h1>转换后，通信图纸能直接读、能接着用吗？</h1><p class="lead">实际运行两张 DWG 的转换流程，并在独立 QGIS 窗口逐一打开成果。图中保留方法自身的颜色、点线面和标签，不再用统一细线重绘掩盖默认显示问题。</p><p>FiberWeave 本次优势：原图箱体编号直接可读、示意对象隔离、源定位信息自动应用，以及住户—箱体、光缆—设施关系的建立。</p><nav><a href="#matrix">简单对比表</a><a href="#Indonesia">印尼对比图</a><a href="#Morocco">摩洛哥对比图</a><a href="#screens">真实 QGIS 截图</a><a href="comparison-table.csv">下载表格 CSV</a></nav></header>
<section id="matrix"><h2>只看与转换质量直接相关的结果</h2><div class="scroll">{matrix}</div><p class="muted">① 箱号行以原图 FAT 层中的 6 个 DMPH 编号为分母，检查同一局部是否实际放置了这些标签。Mola 有其他标签，但未显示这 6 个箱号。② 混入数按冻结源 HANDLE 或严格几何配对证实；通用方法用 ≥，不把未配对到的对象冒充“成功剔除”。③ 关系有效率检查引用的箱体/设施确实存在，不等同于独立人工确认接线正确率。④ 人工样本来自这两张历史开发图纸；未称为陌生图盲测。</p><p class="note">上一版对 CAD To GIS Convert“文字保留为 0”的结论撤回：补齐 GUI 默认的文字/块属性步骤后，两图源文字内容均能在输出中找到。本版区分“属性中有文字”和“打开地图就能看到编号”。</p></section>
{panels}<section id="screens"><h2>真实 QGIS 打开画面</h2><p class="muted">下面是桌面 QGIS 截图，不是模拟界面。为检查细节进行了窗口最大化和视图浏览；原始工程及原生局部工程均可复开。论文局部图由 QGIS 渲染同一份数据和原生样式，统一省略在线底图。</p><div class="shots">{shots}</div></section>
<section><h2>这些差异意味着什么</h2><p><b>通用转换工具：</b>能够保留大量 CAD 几何和文字属性。标签未启用、面填充和视图范围问题可以通过 QGIS 配置改善；本次结果不能推出它们“永远无法显示文字”。它们本次没有建立通信业务关系，不能把点线面数量当成设计交付质量。</p><p><b>Mola：</b>已能生成业务图层、住户和部分标签。印尼样本的短板集中在箱体编号提取、关系字段和吊线误分类。摩洛哥自动接入失败，图中明确留空。</p><p><b>FiberWeave：</b>本次把编号、业务类别、关联字段和源定位关系一起交付。冻结人工检查为 123/124；保留了 1 处原表与源示意图的争议，不把它改成满分。Agent 的问题解释、源证据定位和复核属于此前已跑通的审查链，本版不把规则转换指标全部归功于 Agent，也没有把新模型调用数量当成质量分。</p>
<details><summary>定位、版本与复现口径</summary><p>摩洛哥同一源对象 100704CF 的 DWG GEODATA 声明位置复现偏差：FiberWeave {by['Morocco','fiberweave']['geodata_anchor_error_m']:.2f} m；三个未应用该变换的通用运行结果约 3358 km。这是源声明位置一致性检查，含业务锚点调整，不是外业测量误差。Studio 在上一轮显式提供 GEODATA 参数的正对照已转换成功；本轮比较自动应用能力。</p><p>Sky 1.5.1；02CadGis 4.2.0；Studio 1.0.0；Mola 0.8.0；FiberWeave 当前工作区。Sky 和 02CadGis 调用完整上游转换路径后按 GUI 加载规则构建工程；Studio 运行上游 CLI 后直接加载 GPKG；FiberWeave 完整构建两张交付。Mola 印尼复用同日同提交实际运行成果及内嵌原生样式，未声称再次调用模型。两张原 DWG 哈希保持不变；Studio/Mola 共享 ODA 解码的 DXF 输入。</p><p>源图回放使用实际 ODA DXF 与 ezdxf 渲染。离线字体注册仅解决 Windows 无界面 Qt 字体发现问题，对所有方法一致；没有替换图层样式。摩洛哥依据冻结人工物理箱体范围取图，FiberWeave 显示已变换坐标方向，通用结果保留原 CAD 方向。</p><p><a href="quality-metrics.json">机器可读实测值</a> · <a href="quality-decisions.json">逐对象证据</a> · <a href="native-projects.json">工程、图层与标注清单</a> · <a href="provenance.json">输入与运行来源</a></p></details></section></main><dialog id="viewer"><button onclick="this.parentNode.close()">关闭</button><img></dialog><script>document.querySelectorAll('a.zoom').forEach(a=>a.onclick=e=>{{e.preventDefault();const d=document.getElementById('viewer');d.querySelector('img').src=a.href;d.showModal()}});document.getElementById('viewer').onclick=e=>{{if(e.target.tagName==='DIALOG')e.target.close()}};</script></html>'''
    (OUT/'comparison.html').write_text(body,encoding='utf8')
    md='# 原生转换质量对比\n\n入口：`comparison.html`。表格：`comparison-table.csv`。图：`figure-00/01/02-*.png`。\n\n`projects/` 保存完整与局部 QGIS 工程；`runs/` 保存本次实际转换成果；`screenshots/` 是真实桌面截图；`maps/` 是同数据原生样式的离线渲染。\n\n表格以质量指标为行、方法为列。Mola 摩洛哥失败明确留空。Sky v1 文字为 0 的结论已撤回；保留旧文件追溯，新判断以本目录为准。\n'
    (OUT/'README.md').write_text(md,encoding='utf8')
    print('Report and native figures built:',OUT,flush=True)
if __name__=='__main__':main()

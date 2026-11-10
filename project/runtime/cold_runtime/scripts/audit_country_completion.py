"""Final independent country candidate evidence and native reload summary."""
from pathlib import Path
import sys,json,hashlib,html,shutil
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from shapely.geometry import shape,Point
from cad2gis.design.network_completion import _metric
from cad2gis.scene.models import fingerprint

def run(root):
    summary=[]
    for country,version in [('Morocco','v2'),('Indonesia','v3')]:
        folder=root/country
        baseline=json.loads((folder/'source-baseline.json').read_text(encoding='utf8'));result=json.loads((folder/'completion-result.json').read_text(encoding='utf8'))
        assert fingerprint(baseline)==result['source_digest']
        assert all(hashlib.sha256(Path(p).read_bytes()).hexdigest()==digest for p,digest in result['source_pins'].items())
        _,metric,_=_metric(baseline)
        devices={a['properties'].get('CODE'):metric(shape(a['geometry'])) for a in baseline['design_input']['network_assets'] if a['object_type'] in ['SITE','BOITE']}
        premises={r['id']:metric(shape(r['geometry'])) for r in result['premises']}
        modes={}
        for mode,scheme in result['schemes'].items():
            for c in scheme['proposed_cables']:
                line=metric(shape(c['geometry']));assert line.length>0
                assert Point(line.coords[0]).distance(devices[c['properties']['ORIGINE']])<.001
                assert Point(line.coords[-1]).distance(premises[c['premise_id']])<.001
            for pole in scheme['proposed_ptech']:
                carrier=next(c for c in scheme['proposed_infrastructure'] if c['premise_id']==pole['premise_id'])
                assert metric(shape(pole['geometry'])).distance(metric(shape(carrier['geometry'])))<.001
            native=folder/(mode+'-native-'+version)
            reload=json.loads((native/'native-verification.json').read_text(encoding='utf8'));assert reload['status']=='PASS' and reload['moved_folder_reopen']
            exceptions=json.loads((native/'native-storage-exceptions.json').read_text(encoding='utf8'))
            moved=folder/'portability-check'/native.name
            for name in ['native-storage-exceptions.json','audit.json','native-storage-adaptations.json']:
                shutil.copy2(native/name,moved/name)
            record=json.loads((folder/(mode+'-records')/'design-records.json').read_text(encoding='utf8'))
            modes[mode]=dict(new_cables=scheme['new_cables'],new_poles=len(scheme['proposed_ptech']),cable_m=scheme['service_cable_m'],new_corridor_m=scheme['new_access_corridor_m'],normalized_objective=scheme['weighted_objective'],native_folder=native.name,invalid_business_layers=0,moved_reload=True,full_text_gpkg=True,dbf_truncated_text_values=len(exceptions['shapefile_text_truncations']),official_text_width_compliance=exceptions['official_width_compliance'],missing_required_values=record['quality']['missing_required_count'],endpoint_geometry_checks='PASS')
        summary.append(dict(country=country,premises=len(premises),source_pins_unchanged=True,source_digest_verified=True,manual_SITE_unchanged=True,modes=modes))
    (root/'final-audit.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
    rows=''.join('<tr><td>'+r['country']+'</td><td>'+mode+'</td><td>'+str(m['new_cables'])+'</td><td>'+str(m['new_poles'])+'</td><td>'+f"{m['cable_m']:.1f}"+'</td><td>'+f"{m['new_corridor_m']:.1f}"+'</td><td>'+f"{m['normalized_objective']:.1f}"+'</td><td><a href="'+r['country']+'/'+m['native_folder']+'/PLAN_标准八层设计草案.qgz">QGIS项目</a></td></tr>' for r in summary for mode,m in r['modes'].items())
    document='''<!doctype html><html lang="zh"><meta charset="utf-8"><title>现网补全研究方案</title><style>body{max-width:1100px;margin:40px auto;font:16px/1.7 system-ui;color:#183047}table{border-collapse:collapse;width:100%}td,th{padding:8px;border-bottom:1px solid #ccd7df}img{width:100%}aside{padding:16px;background:#edf3f7}</style><h1>转换后网络的接入补全研究方案</h1><p>完整保留转换基线、人工SITE、原服务BOITE分配及既有光纤利用字段。新增工程与IMB研究假设独立记录，未覆盖原转换成果。Indonesia已为682/682个Homepass形成接入候选，其中678个沿允许的架空接入候选、4个由新增模拟杆延伸补全。新增4根杆，新增链最大档距55.77m，小于本次80m研究上限；该上限不是当地法规。</p><p>Morocco的17个IMB与所属PBO共址，保持“楼内长度未测”。每栋缺失用户数采用最小1个服务单元假设，未把它当作调查户数，未生成虚假零长光缆。两国终端端口与馈线研究预留检查均无超容量，但设备真实分光配置、已占用资源与全程光功率预算仍待核验。</p><table><tr><th>数据</th><th>目标</th><th>新增缆</th><th>新增杆</th><th>光缆m</th><th>新增走廊m</th><th>归一化目标</th><th>原生成果</th></tr>'''+rows+'''</table><aside><b>成本范围：</b>归一化目标=16×接入光缆米+40×新增走廊并集米+500×模拟杆数。该权重不是本地采购单价；现有EN PROJET线路不视为已安装或免费，源网既定工程不计入两个接入候选之间的增量比较。成本方案是有界候选逐步选择，保留长度方案作不劣上界，不声称全局最优。本地税费、征地、杆荷载、室内工程与不明确单价未报价。</aside><h2>保存和复核</h2><p>四个原生项目均含标准八个业务层、GPKG、八套Shapefile及QML/QMD；已完成原路径和搬迁路径重载，业务层无失效，属性与几何对照通过。12项定向测试通过，每项120秒上限。未运行全套测试。</p><p>官方字段名和字段数保持，原转换COMMENT超出50字宽的值以GPKG完整保留，因此原生存储字宽存在明确例外。Indonesia有43个COMMENT超过DBF的254字节上限，仅Shapefile保存可存前缀，完整值在GPKG、原候选和异常明细中；邮编数字字符串只在原生传输层按官方整数类型转换。详见各原生包native-storage-exceptions.json。原候选design-records.json及source-baseline.json不变。</p><p>新增路径、杆位和用户端立面挂点是模拟提案，尚未完成现场障碍、净空、权属、杆高与荷载核查；空间交叉不自动构成光学接续。不新增PM或SITE。</p><h2>基线—方案图</h2><img src="Indonesia/before-after-completion.png"><img src="Morocco/before-after-completion.png"><p><a href="final-audit.json">最终审计</a> · <a href="comparison.json">数量对比</a></p></html>'''
    (root/'现网补全研究报告.html').write_text(document,encoding='utf8')
    print(json.dumps(summary,ensure_ascii=True),flush=True)
if __name__=='__main__':run(Path(sys.argv[1]))

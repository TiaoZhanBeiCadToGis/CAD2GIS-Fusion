"""Package accepted artifacts with exact member hashes; retain all old drafts."""
from pathlib import Path
import sys,json,zipfile,argparse,hashlib
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import read,dump,sha


def package(root):
    assert read(root/'independent-verification.json')['status']=='PASS' and read(root/'corridor-independent-verification.json')['status']=='PASS'
    for mode in ['COST','LENGTH']:
        q=read(root/(mode+'-eight-layer/native-verification.json'));assert q['status']=='PASS' and q['relative_paths'] and q['moved_folder_reopen']
    old=read(root/'prior-artifact-pins.json');assert all(sha(Path(p))==h for p,h in old.items())
    dump(root/'final-review.json',dict(status='PASS_AFTER_IMPORTANT_FIX',reviewer='g46_final_review',important_issue='Independent transport core and topology conservation was initially not reconstructed',resolution='Added actual-path rooted transport reconstruction, source-load derived cores, subtree conservation, BPE capacity and ports; tamper tests observed RED then GREEN',reviewer_conclusion='No remaining material findings in reviewed code, selection, or report',reviewed_native_packaging=False,native_verification_separate=True,related_tests_passed=49))
    (root/'使用说明.txt').write_text('''本包为比赛研究候选，不是施工批准文件。
先打开“自动PM选址与共沟修复对比.html”查看图片、数量、价格口径与人工比较。
QGIS：COST-eight-layer/PLAN_标准八层设计草案.qgz 为当前估价推荐的2PM方案；LENGTH-eight-layer 下同名工程为纯长度4PM方案。
两套八层数据均含GeoPackage与Shape，工程路径相对，可整体移动；未测量室内光缆保持NULL几何。
“自动PM位置与分配.csv”列出经纬度、EPSG32629坐标、服务户数与柜体研究类型。
自动PM源输入仅NRO，51栋1018户、35段审阅通道。源路网独立重建完全一致，候选位置与公共交点独立重放一致。
自动方案共9个已冻候选（两种目标各1至4PM及成本再优化），逐一复算容量、端口、上联芯数、实际光缆长度和共沟土建并集。
人工比较只对比共同线路口径；人工PM开设成本未知，不与自动含PM总价混同比。
PM成本、容量、分光比例、光预算、占地筛选与未测量室内范围见报告，均保留研究属性。管径填充与许可未核验。
截图位置“corridor-fixed-sites-02”是原G45方案的派生修复，非重新冷生成；原G45工程和成果仍保留在原位置，完整重放需原G45父包。自动PM所需本轮源数据和案例全在本包。
所有既有297个G45文件哈希未变。未成功的探索与中间稿保留在工作目录，未混入本交付包。
solver-source.zip 保存本轮代码；manifest.json 给出包内每项文件SHA256。包外archive-verification.json记录ZIP总哈希。
''',encoding='utf8')
    source=root/'solver-source.zip';codefiles=[]
    for folder in [WORK/'cad2gis',WORK/'scripts']:
        codefiles.extend(p for p in folder.rglob('*.py') if '__pycache__' not in p.parts)
    codefiles.extend(WORK/'tests/design'/n for n in ['test_auto_pm.py','test_full_graph_routing.py','test_pm_hierarchy.py','test_construction_alignment.py','test_engineering_quote.py'])
    codefiles.append(WORK/'docs/superpowers/plans/2026-10-31-auto-pm.md')
    with zipfile.ZipFile(source,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for p in sorted(set(codefiles)):z.write(p,p.relative_to(WORK).as_posix())
    allowed=['source-inputs','source-graph-01','independent-source-rebuild-01','prepared-07','independent-preparation-replay-01','auto-cost-02','auto-length-02','auto-cost-refined-03','corridor-fixed-sites-02','COST-records','LENGTH-records','COST-eight-layer','LENGTH-eight-layer']
    members={p.relative_to(root).as_posix():p for name in allowed for p in (root/name).rglob('*') if p.is_file() and '__pycache__' not in p.parts}
    for p in root.iterdir():
        if p.is_file() and p.suffix in {'.html','.png','.csv','.json','.txt'} and p.name not in {'archive-verification.json','manifest.json'}:members[p.name]=p
    members['solver-source.zip']=source
    manifest=dict(version=1,payload_files=len(members),pins={name:sha(p) for name,p in sorted(members.items())},prior_files_preserved=len(old),official_engineering_acceptance=False)
    dump(root/'manifest.json',manifest);members['manifest.json']=root/'manifest.json';target=root/'自动PM选址_共沟修复与人工对比.zip'
    with zipfile.ZipFile(target,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for name,p in sorted(members.items()):z.write(p,name)
    with zipfile.ZipFile(target) as z:
        assert sorted(z.namelist())==sorted(members) and len(z.namelist())==len(set(z.namelist()))
        assert z.testzip() is None
        for name,p in members.items():assert hashlib.sha256(z.read(name)).hexdigest()==sha(p),('ARCHIVE_MEMBER',name)
    verification=dict(status='PASS',archive=target.name,sha256=sha(target),bytes=target.stat().st_size,member_count=len(members),all_member_sha256_match=True,no_duplicate_members=True,prior_files_unchanged=len(old),native_relative_and_moved_reopen=True)
    dump(root/'archive-verification.json',verification);print(json.dumps(verification,ensure_ascii=True),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);a=p.parse_args();package(a.root)

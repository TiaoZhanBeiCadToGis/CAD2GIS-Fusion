"""Read-only replay of the frozen fixed-manual-SITE design field closure.

No solve or native export is performed. Historical inputs are hash checked;
only the requested closure folder receives reports and byte-identical copies.
"""
from pathlib import Path
from collections import Counter
import argparse
import csv
import html
import json
import shutil
import sys

WORK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORK))
from cad2gis.design.independent_runs import read, dump, sha
from cad2gis.design.eight_layer_output import load_schema
from cad2gis.design.design_field_convergence import (
    enrich_design_fields, validate_field_convergence, _protected)
from cad2gis.design.site_permissions import require_site_layer_permissions
from cad2gis.scene.models import fingerprint


def require(condition, message):
    if not condition:
        raise ValueError(message)


def checked_copy(source, target):
    """Never replace an existing artifact; verify an existing exact copy."""
    if not target.exists():
        if source.is_dir():
            shutil.copytree(source, target)
        else:
            shutil.copy2(source, target)
    files = source.rglob('*') if source.is_dir() else [source]
    count = 0
    for path in files:
        if not path.is_file():
            continue
        dest = target / path.relative_to(source) if source.is_dir() else target
        require(dest.is_file() and sha(path) == sha(dest), 'COPIED_ARTIFACT_MISMATCH')
        count += 1
    return dict(source=str(source), target=str(target), files=count,
                byte_identical=True, historical_source_unchanged=True)


def report(repo, output):
    base = repo / 'project/data/output/local_confidential/plugin_demo_analysis'
    parent = base / 'g47_permitted_pm_sites_20261031'
    frozen = base / 'g48_manual_site_field_convergence_20261031/final-records-04'
    output.mkdir(parents=True, exist_ok=True)
    profile = read(frozen / 'source-field-profile.json')
    registry = read(parent / 'formal-site-registry.json')
    selection = read(parent / 'final-selection.json')
    comparison = read(parent / 'comparison.json')
    proof = read(parent / 'independent-verification.json')
    require(proof['status'] == 'PASS', 'PARENT_INDEPENDENT_PROOF')
    schema = load_schema()
    require(sum(map(len, schema.values())) == 141, 'OFFICIAL_141_FIELDS')
    pins = {**profile['source_pins'], **read(frozen / 'parent-pins.json')}
    for path, digest in pins.items():
        require(sha(Path(path)) == digest, 'FROZEN_INPUT_PIN:' + path)
    read_pins = {str(p): sha(p) for p in [
        frozen / 'source-field-profile.json', frozen / 'parent-pins.json',
        parent / 'formal-site-registry.json', parent / 'final-selection.json',
        parent / 'comparison.json', parent / 'independent-verification.json']}
    evidence = dict(status='PASS', publication_status='PROVISIONAL', official_acceptance=False,
        scope='Plan_de_recolement_fixed_manual_NRO_PM1_PM2_only',
        source_profile_digest=fingerprint(profile), source_parent_pin_count=len(pins),
        schema_counts={k:len(v) for k,v in schema.items()}, cases={},
        other_three_templates=dict(names=['EJA02-MRJ02','HCA02','HCA03'],
            status='INTAKE_AUDITS_ONLY_NOT_NEW_OPTIMIZATION', new_solve_complete=False),
        prior_independent_route_cost_verification='G47_PASS; retained by frozen input and protected equality',
        fresh_native_export_performed=False, fresh_native_reload_performed=False)
    matrices = {(layer, field):dict(layer=layer, field=field,
        data_type=spec['type'], dbf_name=spec['dbf_name'], required=spec['required'],
        description=spec['description'], metadata_source=spec['metadata_source'])
        for layer, fields in schema.items() for field, spec in fields.items()}
    expected_counts = {'COST':(6291,12638,9924,3680),'LENGTH':(6778,13628,10699,3952)}
    for mode in ['COST','LENGTH']:
        oldpath = parent / f'{mode}-records/design-records.json'
        newpath = frozen / f'{mode}-records/design-records.json'
        reservepath = frozen / f'{mode}-records/planned-core-reservations.json'
        old, new, reserve = read(oldpath), read(newpath), read(reservepath)
        read_pins.update({str(p):sha(p) for p in [oldpath,newpath,reservepath]})
        replay = enrich_design_fields(old, profile)
        require(replay == new, 'FIELD_REPLAY_NOT_EXACT:' + mode)
        validation = validate_field_convergence(new)
        require(_protected(old) == _protected(new), 'PROTECTED_ROUTE_QUANTITY_CHANGE')
        # Prove all non-field package information survives the enrichment pass.
        excluded = {'layers','field_evidence','field_convergence','quality'}
        require({k:v for k,v in old.items() if k not in excluded} ==
                {k:v for k,v in new.items() if k not in excluded}, 'NON_FIELD_PACKAGE_CHANGED')
        site_before = {r['properties']['CODE']:r['geometry'] for r in old['layers']['SITE']}
        site_after = {r['properties']['CODE']:r['geometry'] for r in new['layers']['SITE']}
        require(site_before == site_after and len(site_after) == 3, 'FIXED_SITE_CHANGED')
        permission = require_site_layer_permissions(new['layers']['SITE'], registry)
        counts = tuple([sum(v is not None for rows in p['layers'].values()
                    for r in rows for v in r['properties'].values()) for p in [old,new]] +
                    [p['quality']['missing_required_count'] for p in [old,new]])
        require(counts == expected_counts[mode], 'FIELD_COUNTS_CHANGED')
        ledger = {(e['layer'],e['code'],e['field']):e for e in new['field_evidence']}
        for layer, fields in schema.items():
            for field, spec in fields.items():
                rows = new['layers'][layer]
                populated = [r for r in rows if r['properties'][field] is not None]
                bases = Counter(ledger[layer,r['properties']['CODE'],field]['basis'] for r in populated)
                rules = Counter(ledger[layer,r['properties']['CODE'],field]['rule_id'] for r in populated)
                matrices[layer,field].update({mode+'_features':len(rows),
                    mode+'_before_populated':sum(r['properties'][field] is not None for r in old['layers'][layer]),
                    mode+'_populated':len(populated),mode+'_missing':len(rows)-len(populated),
                    mode+'_required_missing':len(rows)-len(populated) if spec['required'] else 0,
                    mode+'_source_types':json.dumps(bases,ensure_ascii=False,sort_keys=True),
                    mode+'_rules':json.dumps(rules,ensure_ascii=False,sort_keys=True)})
        # Reconstruct planned demand directly from selected PM and transport cases.
        case = Path(selection[mode]['case'])
        loads = {}
        for folder in sorted(case.glob('pm-*')):
            resultpath = folder / 'result.json'
            result = read(resultpath)
            read_pins[str(resultpath)] = sha(resultpath)
            for key, value in result['check']['budget']['cable_loads'].items():
                require(key not in loads or loads[key] == value, 'RESERVATION_AMBIGUOUS')
                loads[key] = value
        transportpath = case / 'transport.json'
        transport = read(transportpath)
        read_pins[str(transportpath)] = sha(transportpath)
        codes = {r['code']:r['model_id'] for r in new['relationships']['model_codes'] if r['layer']=='CABLE'}
        reservations = {r['cable_code']:r for r in reserve['reservations']}
        require(len(reservations) == len(reserve['reservations']) == len(new['layers']['CABLE']), 'RESERVATION_COVERAGE')
        planned_total = 0
        for row in new['layers']['CABLE']:
            p = row['properties']; model = codes[p['CODE']]; r = reservations[p['CODE']]
            demand = transport['segments'][int(model.split(':')[1])]['cores'] if model.startswith('transport:') else loads[model]
            require(r['planned_reserved_cores'] == demand and r['capacity'] == p['CAPACITE']
                and 0 <= demand <= p['CAPACITE']
                and r['remaining_after_planned_allocation'] == p['CAPACITE']-demand, 'RESERVATION_SOURCE_CAPACITY')
            require(p['NB_FIBRE_UTIL'] == 0 and p['NB_FIBRE_DISP'] == p['CAPACITE'], 'DEPLOYED_USAGE_SEMANTICS')
            planned_total += demand
        null_indoor = [r for r in new['layers']['CABLE'] if r['geometry'] is None]
        require(all(r['properties']['LONGUEUR'] is None for r in null_indoor), 'UNMEASURED_INDOOR_LENGTH')
        require(all(r['properties']['FABRIQUANT'] is None for layer in ['BOITE','CABLE'] for r in new['layers'][layer]), 'UNKNOWN_MANUFACTURER_FILLED')
        native = read(output / f'{mode}-eight-layer/native-verification.json') if (output / f'{mode}-eight-layer/native-verification.json').exists() else read(frozen / 'COST-eight-layer/native-verification.json')
        require(native['status']=='PASS' and native['official_acceptance'] is False, 'NATIVE_PROVISIONAL_PROOF')
        for layer in schema:
            require(native['checks'][layer]['gpkg']['fields'] == list(schema[layer]), 'NATIVE_FIELD_SCHEMA')
            require(native['checks'][layer]['gpkg']['records'] == len(new['layers'][layer]), 'NATIVE_RECORD_COUNTS')
        evidence['cases'][mode] = dict(field_replay_exact=True, field_validation=validation,
            fixed_site_codes_and_geometry_preserved=site_after, pm_permissions=permission,
            protected_route_topology_quantity_digest=_protected(new),
            route_geometry_topology_cost_unchanged=True, before_populated=counts[0],
            after_populated=counts[1], before_missing_required=counts[2], after_missing_required=counts[3],
            total_cells=len(new['field_evidence']), missing_cells=len(new['field_evidence'])-counts[1],
            planned_reservation=dict(status='PASS', covered_cables=len(reservations),
                source_case=str(case), source_replay_exact=True,
                sum_of_segment_reservations=planned_total,
                sum_is_not_distinct_households=True, each_segment_reserved_le_capacity=True,
                deployed_used_zero=True), unknown_manufacturer_retained=True,
            unmeasured_indoor_cables_retained=len(null_indoor),
            selection=selection[mode], native_status=native['status'],
            native_proof_scope='PREVIOUS_NATIVE_EXPORT_AND_RELOAD; schema/counts matched here')
        print(mode + ': exact replay, protected values and planned reservations PASS', flush=True)
    # COST is the prior successful native export, copied with all relative assets.
    evidence['copies'] = [checked_copy(frozen/'COST-eight-layer', output/'COST-eight-layer'),
        checked_copy(parent/'已确认SITE_成本与纯长度线路.png', output/'已确认SITE_成本与纯长度线路.png')]
    matrix = output/'141字段来源与缺失矩阵.csv'
    with matrix.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(next(iter(matrices.values()))))
        writer.writeheader();writer.writerows(matrices.values())
    require(len(matrices)==141, 'MATRIX_FIELD_COUNT')
    for path, digest in {**pins,**read_pins}.items():
        require(sha(Path(path)) == digest, 'READ_INPUT_CHANGED')
    evidence['source_parent_inputs_unchanged']=True
    evidence['read_input_pins']=read_pins
    dump(output/'fixed-site-closure-evidence.json', evidence)
    def row(values):
        return '<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in values)+'</tr>'
    fieldrows=''.join(row([m, c['before_populated'],c['after_populated'],c['before_missing_required'],c['after_missing_required'],c['missing_cells'],c['unmeasured_indoor_cables_retained']]) for m,c in evidence['cases'].items())
    costrows=''.join(row([r['mode'],f"{r['cable_m']:.2f}",f"{r['civil_m']:.2f}",f"{r['line_cost_excluding_pm_mad_ht']:.2f}",f"{r['pm_opening_cost_mad_ht']:.2f}",f"{r['total_including_pm_mad_ht']:.2f}"]) for r in comparison['selected_comparison'])
    manual=comparison['manual_reference']
    costrows+=row(['人工参照',f"{manual['cable_m']:.2f}",f"{manual['civil_m']:.2f}",f"{manual['line_cost_excluding_pm_mad_ht']:.2f}",'未知','不能同口径相加'])
    text=f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>固定人工SITE设计闭环核验</title>
<style>body{{font:16px/1.6 system-ui,sans-serif;max-width:1200px;margin:36px auto;padding:0 24px;color:#163047}}table{{border-collapse:collapse;width:100%;font-size:14px}}td,th{{border:1px solid #cbd5df;padding:8px;text-align:left}}th{{background:#e8f0f5}}.status{{background:#fff3d3;padding:16px}}img{{max-width:100%}}a{{color:#075bb1}}</style>
<h1>固定人工 NRO / PM1 / PM2 · 设计与字段闭环</h1><p>2026-11-01 · Plan_de_récolement · G47 → G48 final-records-04 → G50</p>
<p class="status"><b>PROVISIONAL：研究设计草案，非正式工程验收。</b>本次完成固定人工SITE方案的只读重放、字段来源和计划芯数核验；未进行新的选址、求解或原生导出。EJA02-MRJ02、HCA02、HCA03目前仅完成输入审计，三套尚未完成新优化，不能称四模板均已优化。</p>
<p><a href="COST-eight-layer/PLAN_标准八层设计草案.qgz">成本方案 QGIS</a> · <a href="LENGTH-eight-layer/PLAN_标准八层设计草案.qgz">纯长度方案 QGIS</a> · <a href="141字段来源与缺失矩阵.csv">141字段来源与缺失矩阵</a> · <a href="fixed-site-closure-evidence.json">机器核验证据</a></p>
<h2>范围与证据</h2><p>三个SITE编码和坐标保持原样，两个人工PM只在已登记的场勘及安装许可范围内使用；许可文件未被独立审签。COST / LENGTH均精确重放 enrich_design_fields(G47, 冻结profile)，结果与G48逐值相等；源文件及父设计摘要未变，路线、拓扑、数量与费用不受字段补齐影响。G47已有独立路线和费用校验，本次以摘要绑定和保护值相等延续其证据，不声称重新求得全局最优。</p>
<p>正式业务结构恰为8层141字段：SITE 16、BOITE 25、PTECH 18、IMB 32、CABLE 24、INFRASTRUCTURE 13、ZPM 7、ZNRO 6。空层保持合法结构；无证据不制造对象。每个字段单元保留来源类型、规则和状态；项目唯一值、图关系、设计默认值与源事实分开记录。</p>
<h2>实际字段完整度</h2><table><tr><th>方案</th><th>补齐前非空</th><th>补齐后非空</th><th>前必填缺失</th><th>后必填缺失</th><th>后全部NULL</th><th>未测室内光缆</th></tr>{fieldrows}</table>
<p>字段数是单元格数而非对象数。未知新设备厂家、产品参数及未实测室内长度/几何继续为NULL；不以猜测值消除缺失。必填缺失仍然存在，因此自动核验PASS不能当作正式验收。CSV逐字段列出对象数、填充数、缺失数、必填缺失及来源/规则频次；空层的零缺失不代表已设计该层。</p>
<h2>线路与费用比较</h2><table><tr><th>方案</th><th>光缆m</th><th>共享土建m</th><th>线路价MAD HT</th><th>PM开启价MAD HT</th><th>研究模型合计MAD HT</th></tr>{costrows}</table>
<p>人工参照仅能比较不含PM的线路价，人工PM价未知。两个方案显示PM开启价130000；模型合计还保留既有模型中的其他费用，不能直接把两列相加解释为完整工程报价。纯长度方案不把费用作为优化目标，表中费用为事后同口径测算。上述价格均属研究价表范围，不是采购或施工报价。</p>
<h2>计划芯数与部署用纤</h2><p>所有CABLE恰好对应一条计划预留记录，逐条从选中PM结果及传输段重新读取负载，核验预留≥0、预留≤容量、剩余=容量−预留。各段预留总和不是独立住户数。新建未部署光缆NB_FIBRE_UTIL=0、NB_FIBRE_DISP=CAPACITE；计划预留独立保存，不能写成已占用芯数。光功率、6端口设备约束及容量目录是研究假设，未获得产品级认证。</p>
<h2>当前线路图</h2><p>以下为G47固定人工SITE已确认线路图；字段补齐未改线。COST原生包逐文件原样复制至G50，LENGTH为G50既有PASS导出；本次只核对其原生证据中的字段和记录数，没有重新打开QGIS。</p><a href="已确认SITE_成本与纯长度线路.png"><img alt="固定人工SITE成本与纯长度线路" src="已确认SITE_成本与纯长度线路.png"></a></html>'''
    (output/'固定人工SITE_设计闭环报告.html').write_text(text,encoding='utf-8')
    print(json.dumps(dict(status='PASS', matrix_rows=len(matrices), output=str(output)),ensure_ascii=False),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--repo',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();report(a.repo,a.output)

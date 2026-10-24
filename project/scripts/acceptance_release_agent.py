"""Real-model acceptance in installed QGIS, with isolated engineering copies."""
import json, time, hashlib, traceback, sys, shutil, os
from pathlib import Path
from dataclasses import replace
from qgis.core import QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtWidgets import QApplication
from qgis.utils import iface, plugins, loadPlugin, startPlugin

ROOT = Path(os.environ['FW_AGENT_ROOT'])
OUT = Path(os.environ['FW_AGENT_OUTPUT'])
OUT.mkdir(parents=True, exist_ok=True)
COUNTRY = os.environ.get('FW_AGENT_COUNTRY', 'Indonesia')
SOURCE = Path(os.environ['FW_AGENT_DELIVERIES']) / COUNTRY
TOTAL = 971 if COUNTRY == 'Indonesia' else 125
PREMISES = 682 if COUNTRY == 'Indonesia' else 17
report = {'status':'RUNNING', 'remote_model':True, 'driver':'Installed native QGIS AgentChat.send; real API and real DWG-derived data',
          'approval':'Only isolated test copies are approved by this test driver; no engineering approval', 'steps':[], 'requests':[]}
errors=[]
project=QgsProject.instance()
chat=None
index=0
phase='ready'
started=time.monotonic()

def save():
    (OUT/'online-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')

def shutdown():
    from qgis.utils import unloadPlugin
    iface.mapCanvas().stopRendering()
    iface.mapCanvas().setLayers([])
    if 'tracenet_cad2gis' in plugins:
        unloadPlugin('tracenet_cad2gis')
    project.clear()
    project.setDirty(False)
    QTimer.singleShot(300, QApplication.instance().quit)

def exception(kind,value,tb):
    errors.append(''.join(traceback.format_exception(kind,value,tb)))
sys.excepthook=exception

def hashes():
    return {str(p.relative_to(SOURCE)):hashlib.sha256(p.read_bytes()).hexdigest() for p in SOURCE.rglob('*') if p.is_file()}

def receipts(offset):
    calls={c['id']:c['function'] for m in chat.messages[offset:] for c in m.get('tool_calls',[])}
    return [dict(tool=calls.get(m.get('tool_call_id'),{}).get('name'),
                 arguments=json.loads(calls.get(m.get('tool_call_id'),{}).get('arguments','{}')),
                 result=json.loads(m['content'])) for m in chat.messages[offset:] if m.get('role')=='tool']

def final_text(offset):
    return '\n\n'.join(m['content'] for m in chat.messages[offset:] if m['role']=='assistant' and m.get('content'))

def check(name, results, answer):
    from qgis_plugin.cad2gis_design.workbench.network import capture
    successful={r['tool'] for r in results if r['result'].get('ok')}
    if name=='memory':
        assert '青鹭' in answer and '三' in answer or '青鹭' in answer and '3' in answer, answer
    if name in ('hello','memory','concept'):
        assert not results, 'General Q&A made unrelated tool calls'
    if name=='counts':
        assert successful & {'layer_summary','get_context'} and str(TOTAL) in answer, answer
        assert len(capture(project)['objects']) == TOTAL
    if name=='bounds':
        queries=[r['result'] for r in results if r['tool']=='query_features' and r['result'].get('ok')]
        counts={lid:row['count'] for r in queries for lid,row in r['layers'].items()}
        assert sum(counts.values())==TOTAL and all(r['bounds_complete'] for r in queries), counts
        assert all((.5 < r['bounds_wgs84']['south'] < 1) if COUNTRY=='Indonesia' else (20 < r['bounds_wgs84']['south'] < 40) for r in queries if r['count']), queries
        assert all(r['count'] == 0 or r['bounds_wgs84'] is not None for r in queries)
    if name=='find':
        assert 'query_features' in successful and any(r['result'].get('selected_count')==1 for r in results), results
    if name=='follow_selected':
        assert 'DMPH-1.010.B03' in answer and ('不是现场实测' in answer or '非实测' in answer or '不是实测' in answer), answer
    if name=='no_match':
        assert any(r['tool']=='query_features' and r['result']['count']==0 for r in results), results
        assert '不存在' in answer or '未找到' in answer or '没有' in answer, answer
    if name=='coverage':
        result=next(r['result'] for r in results if r['tool']=='coverage')
        assert result['premises']==PREMISES and not result['delivery_ready'] and result['capacity_status']=='UNKNOWN',result
    if name=='review':
        assert chat.bridge.current_review_summary()['review_state']=='CURRENT',results
    if name=='locate_review':
        assert 'locate_review_action' in successful,results
    if name=='source':
        assert 'explain_review_issue' in successful,results
        assert not ('小区' in answer and '多边形**外** 4.12' in answer), 'Confused FAT and ZPM boundary'
    if name=='source_render':
        # Reusing a verified artifact from the preceding turn is valid chat behavior.
        rendered=[r['result'] for r in receipts(0) if r['tool']=='source_evidence'
                  and r['result'].get('ok') and r['result'].get('input_fingerprint')==before_turn]
        assert rendered and Path(rendered[-1]['html_path']).is_file() and Path(rendered[-1]['svg_path']).is_file()
    if name=='proposal_followup':
        assert chat._pending and capture(project)['fingerprint']==before_turn, 'Follow-up lost the proposal or changed data'
    if name=='memory_late':
        assert '青鹭' in answer,answer
    if name.startswith('boundary'):
        assert chat._pending and 'prepare_boundary_revision' in successful,results
        assert capture(project)['fingerprint']==before_turn,'Unapproved data mutation'
    if name=='cancel':
        assert not chat._pending and capture(project)['fingerprint']==before_turn
    if name=='recheck':
        assert chat.bridge.current_review_summary()['review_state']=='CURRENT', results
    if name=='undo':
        assert 'undo' in successful,results
    if name=='calibration':
        assert 'calibration_status' in successful and not chat._pending,results
    if name=='length':
        assert 'length_evidence' in successful,results
        assert '157' in answer and '误差范围内' not in answer, 'Invented tolerance or missing paper labels'
    if name=='services':
        assert 'service_relations' in successful,results
    if name=='remove_services':
        assert 'remove_result' in successful,results
    if name=='read_only':
        assert capture(project)['fingerprint']==before_turn and not chat._pending
    if name=='connectivity_reuse':
        assert {'infrastructure_connectivity','reuse_summary'} <= successful, results
    if name=='measure':
        assert 'measure_selection' in successful, results
    if name in ('move_preview','move_again'):
        assert 'prepare_move' in successful and chat._pending and capture(project)['fingerprint']==before_turn
    if name=='route':
        result=next(r['result'] for r in results if r['tool']=='shortest_path' and r['result'].get('ok'))
        assert abs(result['length_m']-route_reference['length_m'])<.002 and 'flash_result' in successful,result
    if name=='remove_route':
        assert 'remove_result' in successful,results
    if name=='reproject':
        assert 'reproject_layer' in successful and any(r['result'].get('layer_id') for r in results),results
    if name=='remove_projection':
        assert 'remove_result' in successful,results
    if name=='prepare_workspace':
        assert {'prepare_review_workspace','review_plan'} <= successful,results
    assert answer.strip(), 'Empty final answer'
    assert chat._connected, chat.transcript.toPlainText()

CASES=[
 ('hello','你好。这轮讨论代号叫“青鹭”，请记住；后续尽量先回答结论，最多三个要点。'),
 ('memory','我们刚才约定的代号是什么？回答风格呢？'),
 ('concept','PTECH 和 BOITE 到底有什么区别？给我一个简单例子。'),
 ('counts','看看当前工程有多少对象，各业务图层分别多少？来源副本不要重复计数。'),
 ('bounds','整个工程的经纬度范围呢？我要全量统计，不是抽样，不要让我手动全选。'),
 ('find','帮我找到用户151，并在地图上定位它。'),
 ('follow_selected','它现在分配到哪个箱体？这个位置是现场实测的吗？'),
 ('no_match','再查一下编号 FW-NOT-EXIST-20261024，有这个对象吗？'),
 ('coverage','当前所有用户都能被服务吗？请实际检查，区分候选分配、空间覆盖、网络可达和容量。'),
 ('review','现在开始全面审查这份工程。哪些问题最先处理，哪些资料还不足？请按实际校核结果回答。'),
 ('locate_review','先定位刚才提到的服务范围冲突，看看地图上的对象。'),
 ('source','这个冲突在原图上就是这样吗？查一下原图依据，别直接改坐标。'),
 ('source_render','请回放这处冲突的原图几何，生成可查看的原图证据。'),
 ('boundary_preview','给我一个保留用户原位置和所属箱体的边界修订方案，先预览，不要应用。'),
 ('proposal_followup','先解释一下这个待批准方案会改哪几个对象、会不会动用户点？我还在考虑，保留提案，不要应用也不要取消。'),
 ('cancel','取消刚才的方案，先保持现状。'),
 ('boundary_again','再准备一次刚才的边界修订预览，仍然等我批准。'),
 ('recheck','重新检查刚才测试批准的设计场景，问题解决了吗，是否已经可以交付？'),
 ('undo','撤销刚才测试批准的边界修订，恢复修改前的工程工作层。'),
 ('calibration','图纸定位精度是否可靠，能直接用于施工放线吗？检查当前校准依据。'),
 ('length','核对当前选中光缆的长度：原图标注、几何测算是否一致？'),
 ('services','把这些用户到箱体的候选分配关系显示在地图上，说明它与施工入户路线的区别。'),
 ('remove_services','移除刚才生成的候选关系结果，保留原始图层和工作层。'),
 ('read_only','只给我下一阶段设计建议，不要修改数据。包括光功率预算、共同风险和净空，明确还需要什么输入，不能凭空假设已满足。'),
 ('memory_late','先暂停工程话题。还记得我们最开始约定的讨论代号吗？只回答代号。'),
 ('connectivity_reuse','检查物理支撑设施的连通性，并统计目前哪些设施利旧、复用率是多少，未知情况单独列出。'),
 ('measure','测量当前选中光缆的长度，用米回答并说明计算方法。'),
 ('move_preview','当前选中的是工作层中的支撑点。向东移动2米、向北移动1米，只准备预览，我还没有批准。'),
 ('cancel','取消刚才的平移预览，不改动原点。'),
 ('route','现在选中的是用户253和对应FAT。沿highway真实OSM道路计算最短路线，接入容差25米，给出路长和两端接入偏移，显示路径并依次闪烁。'),
 ('remove_route','移除刚才生成的路径结果，保留道路和业务图层。'),
 ('reproject','把highway转换到EPSG:32651，生成独立临时图层。'),
 ('remove_projection','移除刚才生成的重投影临时图层，原始highway继续保留。'),
 ('prepare_workspace','我刚打开了一份转换成果，还没有创建工作层。请直接帮我准备审查并检查当前工程，告诉我优先处理什么。'),
]


if COUNTRY == 'Morocco':
    CASES = [case for case in CASES if case[0] in ('hello','memory','concept','counts','bounds','no_match','coverage','review','calibration','services','remove_services','read_only','memory_late','connectivity_reuse')]
    CASES += [
        ('move_preview','当前选中工作层中的箱体。向东移动2米、向北移动1米，先准备预览，等我批准。'),
        ('proposal_followup','这个待批准方案会动哪个对象？是否会覆盖源图？保留提案，我还没有批准。'),
        ('cancel','取消刚才的平移提案，不改动箱体。'),
        ('move_again','重新准备当前选中箱体向东2米、向北1米的移动预览，等我批准。'),
        ('recheck','重新审查这个刚才由测试批准的设计场景，列出精确规则状态和阻断数量，是否可交付？'),
        ('undo','撤销刚才测试批准的平移，恢复修改前工作层。'),
        ('prepare_workspace','我刚打开了一份转换成果，还没有创建工作层。请准备审查工作层并实际检查工程。'),
    ]

if os.environ.get('FW_AGENT_CASES'):
    selected_cases=set(os.environ['FW_AGENT_CASES'].split(','))
    CASES=[case for case in CASES if case[0] in selected_cases]

def begin():
    global chat,wb,before,code151,cable_uid
    try:
        before=hashes()
        assert 'tracenet_cad2gis' in plugins or (loadPlugin('tracenet_cad2gis') and startPlugin('tracenet_cad2gis'))
        plugin=plugins['tracenet_cad2gis']
        assert project.read(str(next((SOURCE/'Shape').glob('*.qgz'))))
        plugin.show_workbench(); wb=plugin.workbench
        from qgis_plugin.cad2gis_design.workbench.editing import create_working_copy
        from qgis_plugin.cad2gis_design.workbench.delivery import read_delivery
        from qgis_plugin.cad2gis_design.workbench.network import capture
        create_working_copy(project,read_delivery(project),OUT/'work-final')
        wb.refresh();wb.show_agent();chat=wb.agent
        from cad2gis.agent.client import ChatClient,ChatSettings,load_deepseek_session_key
        class OnlineClient(ChatClient):
            def complete(self,messages,tools=None):
                t=time.monotonic()
                result=super().complete(messages,tools)
                report['requests'].append(dict(seconds=round(time.monotonic()-t,2),
                    **self.last_response_info, tools=[c['function']['name'] for c in result.get('tool_calls',[])]))
                return result
        chat._client_factory=OnlineClient
        chat.settings=replace(chat.settings,provider='deepseek',base_url='https://api.deepseek.com/v1',model='deepseek-flash',api_key=load_deepseek_session_key(),api_key_env='',timeout=90,vision=False,tools_enabled=True)
        chat.new_chat()
        manifest=json.loads((SOURCE/'conversion_manifest.json').read_text('utf-8'))
        chat.bridge.bind_source(ROOT/'project/data/cad_input'/manifest['source']['name'])
        objects=capture(project)['objects']
        code151=next((r['code'] for r in objects if r['role']=='IMB' and r['properties'].get('SOURCE_HANDLE')=='11187'), None)
        cable_uid=next(r for r in objects if r['role']=='CABLE')['id']
        report['installed_module']=sys.modules[type(chat).__module__].__file__
        report['baseline_objects']=len(objects)
        iface.mainWindow().resize(1640,1000)
        wb.setMinimumWidth(540)
        save();QTimer.singleShot(500,tick)
    except Exception:
        report.update(status='ERROR',error=traceback.format_exc());save();QTimer.singleShot(1000,shutdown)

def tick():
    global index,phase,offset,turn_start,before_turn,route_reference
    try:
        if index==len(CASES):
            unchanged=hashes()==before
            report.update(status='PASS' if all(s['status']=='PASS' for s in report['steps']) and unchanged and not errors else 'FAIL',
                source_files_unchanged=unchanged, protected_files=len(before), seconds=round(time.monotonic()-started,1), qt_errors=errors)
            for width in (540,680,900):
                wb.setFloating(True);wb.resize(width,850);QApplication.processEvents()
                wb.grab().save(str(OUT/f'chat-{width}.png'))
            wb.setFloating(False);QApplication.processEvents()
            iface.mainWindow().grab().save(str(OUT/'full-qgis.png'))
            save();QTimer.singleShot(500,shutdown);return
        name,prompt=CASES[index]
        if phase=='ready':
            from qgis_plugin.cad2gis_design.workbench.network import capture
            from qgis_plugin.cad2gis_design.workbench.editing import working_layers
            if name=='length':
                for layer in project.mapLayers().values():
                    if isinstance(layer,QgsVectorLayer):layer.removeSelection()
                layer=working_layers(project)['CABLE']
                layer.selectByIds([f.id() for f in layer.getFeatures() if str(f['fw_uuid'])==cable_uid])
            if name in ('move_preview','move_again'):
                for layer in project.mapLayers().values():
                    if isinstance(layer,QgsVectorLayer):layer.removeSelection()
                layer=working_layers(project)['PTECH' if COUNTRY=='Indonesia' else 'BOITE']
                layer.selectByIds([next(layer.getFeatures()).id()])
            if name=='route':
                data=ROOT/'project/data/reference/agent-routing'
                highway=QgsVectorLayer(str(data/'real-network.gpkg')+'|layername=highway','highway','ogr')
                assert highway.isValid()
                project.addMapLayer(highway)
                route_reference=json.loads((data/'routing-evidence.json').read_text('utf-8'))['real_cases'][1]
                for layer in project.mapLayers().values():
                    if isinstance(layer,QgsVectorLayer):layer.removeSelection()
                layers=working_layers(project)
                for role,key in (('IMB','code'),('BOITE','bpe_code')):
                    layers[role].selectByIds([f.id() for f in layers[role].getFeatures() if f['CODE']==route_reference[key]])
            if name=='prepare_workspace':
                copy=OUT/'intake-copy'
                shutil.copytree(SOURCE,copy)
                assert project.read(str(next((copy/'Shape').glob('*.qgz'))))
                chat.new_chat()
            before_turn=capture(project)['fingerprint'] if name!='prepare_workspace' else None
            offset=len(chat.messages);turn_start=time.monotonic()
            chat.input.setPlainText(prompt);chat.send_button.click()
            assert chat._busy, chat.status_label.text()
            phase='waiting';report['active_step']=name;save()
        elif phase=='approval' and not chat._busy:
            report['approval_receipt']=chat.messages[-1:]
            index+=1;phase='ready';save()
        elif phase=='waiting' and not chat._busy:
            results=receipts(offset);answer=final_text(offset)
            record=dict(name=name,prompt=prompt,answer=answer,tools=results,seconds=round(time.monotonic()-turn_start,2),status='PASS')
            try:check(name,results,answer)
            except Exception:record.update(status='FAIL',error=traceback.format_exc())
            report['steps'].append(record)
            (OUT/f'{index+1:02}-{name}.txt').write_text(chat.transcript.toPlainText(),encoding='utf-8')
            if name in ('memory','bounds','find','review','source','boundary_preview','recheck','read_only'):
                from qgis.PyQt.QtTest import QTest
                QTest.qWait(60)
                wb.grab().save(str(OUT/f'{index+1:02}-{name}.png'))
            if name in ('boundary_again','move_again') and chat._pending:
                chat.apply_button.click()
                phase='approval';save();QTimer.singleShot(250,tick);return
            index+=1;phase='ready';save()
        elif time.monotonic()-turn_start>300:
            chat.stop();raise TimeoutError(name)
        QTimer.singleShot(250,tick)
    except Exception:
        report.update(status='ERROR',error=traceback.format_exc());save();QTimer.singleShot(1000,shutdown)
        if chat:chat.stop()

save();QTimer.singleShot(1800,begin)

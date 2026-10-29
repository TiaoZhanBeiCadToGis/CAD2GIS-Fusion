import { parsePoints, previewIsCurrent, sourceBusinessIds, sourceQuery } from './workspace-model.mjs'
const q = id => document.getElementById(id), L = window.L
const base = location.pathname.replace(/\/ui\/?$/, ''), prefix = base.startsWith('/api/') ? '/api' : ''
const absolute = value => value?.startsWith('/delivery-review/') ? prefix + value : value
const colors = {SITE:'#11788a',BOITE:'#2261b0',PTECH:'#665283',IMB:'#4e8063',CABLE:'#b5223d',INFRASTRUCTURE:'#bd7518',ZPM:'#448a73',ZNRO:'#645388'}
let meta, handover, business = [], state = {revision:0,points:[],dirty:false}, pick = null, tile, sourceGeneration=0, sourceController, sourceRows=[], sourceOffset=0, sourceTimer, busy=true, sourceSearch="", selectionGeneration=0
const sourceMap = L.map('source-map',{crs:L.CRS.Simple,preferCanvas:true,minZoom:-12,zoomAnimation:false}).setView([0,0],0)
const businessMap = L.map('business-map',{preferCanvas:true,zoomAnimation:false}).setView([0,0],2)
const sourceGroup=L.featureGroup().addTo(sourceMap), businessGroup=L.featureGroup().addTo(businessMap),sourceSelected=L.featureGroup().addTo(sourceMap),businessSelected=L.featureGroup().addTo(businessMap),sourcePoints=L.featureGroup().addTo(sourceMap),targetPoints=L.featureGroup().addTo(businessMap)
const hidden = new Set(), byBusiness = new Map()
L.control.scale({imperial:false}).addTo(businessMap)
function node(tag, text, attrs={}) { const n=document.createElement(tag);if(text!=null)n.textContent=String(text);Object.assign(n,attrs);return n }
function status(text,error=false) {q('status').textContent=text;q('status').classList.toggle('error',error)}
async function api(path='', options={}) {
  const response=await fetch(base+path,{cache:'no-store',...options,headers:{'Content-Type':'application/json',...options.headers}})
  const data=await response.json().catch(()=>({}))
  if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:JSON.stringify(data.detail||data)||`HTTP ${response.status}`)
  return data
}
async function action(work) {if(busy)return;busy=true;buttons();try{await work();await refreshHandover()}catch(error){status(error.message,true)}finally{busy=false;buttons()}}
function buttons() {
  q('next-action').disabled=busy||!handover||state.dirty;
  q('restore-parent').disabled=busy||state.dirty;
  for(const button of q('versions').querySelectorAll('button'))button.disabled=busy||state.dirty;
  for(const input of q('points').querySelectorAll('input,select,button'))input.disabled=busy||Boolean(meta?.registration_applied);
  for(const id of ['target-crs','method','tolerance','import'])q(id).disabled=busy||Boolean(meta?.registration_applied)
  for(const id of ['save','fit','reload-state','add-point'])q(id).disabled=busy||(meta?.registration_applied&&id!=='reload-state')
  q('preview').disabled=busy||meta?.registration_applied||state.dirty||!state.report?.parameters
  q('apply').disabled=busy||meta?.registration_applied||!previewIsCurrent(state)
  q('clear-preview').disabled=busy||!state.preview
  q('review-state').textContent=`保存版本 ${state.revision} · ${state.points.length} 个点 · ${state.dirty?'有未保存修改':'已保存'} · ${meta?.registration_applied?'当前派生版本；点表只读':'原交付未修改'}`
}
function changed() { state.dirty=true;state.preview=null;q('preview-badge').hidden=true;drawBusiness();buttons();q('fit-status').textContent='点表已修改，旧拟合与预览失效；保存后重新拟合。' }
function boundsOf(features, key='geometry') {
  const b=[Infinity,Infinity,-Infinity,-Infinity]
  function visit(c){if(!Array.isArray(c))return;if(typeof c[0]==='number'){if(Number.isFinite(c[0])&&Number.isFinite(c[1])){b[0]=Math.min(b[0],c[0]);b[1]=Math.min(b[1],c[1]);b[2]=Math.max(b[2],c[0]);b[3]=Math.max(b[3],c[1])}}else c.forEach(visit)}
  function geom(g){if(g?.type==='GeometryCollection')g.geometries.forEach(geom);else visit(g?.coordinates)}
  features.forEach(f=>geom(f[key]));return b.every(Number.isFinite)?b:null
}
function fitBounds(map,b,maxZoom) {if(b)map.fitBounds([[b[1],b[0]],[b[3],b[2]]],{padding:[25,25],maxZoom})}
function fitNetwork(){fitBounds(sourceMap,boundsOf(business,'native_geometry')||meta.layout_bounds?.[q('layout').value],5);fitBounds(businessMap,boundsOf(business),18)}
function featureLayer(f,selected=false,isSource=false) {
  const layer=L.geoJSON(f,{style:()=>({color:selected?'#e65e12':isSource?'#658278':colors[f.layer]||'#617581',weight:selected?3:isSource?.8:1.6,fillOpacity:selected?.13:.04}),pointToLayer:(_f,ll)=>L.circleMarker(ll,{radius:selected?7:isSource?2: f.layer==='SITE'?5:3,color:selected?'#e65e12':isSource?'#658278':colors[f.layer]||'#617581',weight:1,fillOpacity:.65})})
  return layer
}
function drawBusiness() {
  businessGroup.clearLayers();businessSelected.clearLayers();byBusiness.clear()
  const features=state.preview?.features||business
  for(const f of features){if(!f.geometry||hidden.has(f.layer))continue;const layer=featureLayer(f);const p=f.properties||{};layer.bindTooltip(node('span',`${f.layer} · ${p.DISPLAY_LABEL||p.CODE||p.HANDLE||f.id}`));layer.on('click',e=>{if(pick?.side==='target')return;L.DomEvent.stopPropagation(e);selectBusiness(f)});layer.addTo(businessGroup);byBusiness.set(f.id,layer)}
  q('preview-badge').hidden=!state.preview
}
function drawSource(features,append=false) {
  if(!append){sourceGroup.clearLayers();sourceRows=[]}sourceRows.push(...features)
  for(const f of features){if(!f.geometry)continue;const p=f.properties||{},layer=featureLayer(f,false,true);layer.bindTooltip(node('span',`${p.type} / ${p.handle} / ${p.text||p.layer||''}`));layer.on('click',e=>{if(pick?.side==='source'){acceptSource(e.latlng,f);L.DomEvent.stopPropagation(e);return}L.DomEvent.stopPropagation(e);selectSource(f)});layer.addTo(sourceGroup)
    if(sourceMap.getZoom()>0){for(const c of [{text:p.text,geometry_wcs:f.geometry},...(p.components||[])]){const g=c.geometry_wcs;if(c.text&&g?.type==='Point')L.marker([g.coordinates[1],g.coordinates[0]],{interactive:false,icon:L.divIcon({className:'source-text',html:node('span',c.text).outerHTML})}).addTo(sourceGroup)}}
  }
}
async function loadSource(more=false, extra={}) {
  if(!meta)return
  const current=++sourceGeneration;sourceController?.abort();sourceController=new AbortController()
  const b=sourceMap.getBounds();if(Object.hasOwn(extra,'q'))sourceSearch=extra.q;const params=sourceQuery({layout:q('layout').value,query:sourceSearch,offset:more?sourceOffset:0,bbox:[b.getWest(),b.getSouth(),b.getEast(),b.getNorth()]})
  try {const res=await api('/source?'+params,{signal:sourceController.signal});if(current!==sourceGeneration)return;drawSource(res.features,more);sourceOffset=res.offset+res.returned;q('source-count').textContent=`本范围 ${res.matched} 个来源实例；已显示 ${sourceRows.length} · 布局总数 ${res.total} · 未解码 ${res.unsupported_count}。${res.has_more?'可继续加载，或放大范围。':''}`;q('source-more').hidden=!res.has_more;if(extra.q){fitBounds(sourceMap,boundsOf(res.features),5);if(res.features[0])selectSource(res.features[0])}}catch(e){if(e.name!=='AbortError')status('源实体读取失败：'+e.message,true)}
}
sourceMap.on('moveend',()=>{clearTimeout(sourceTimer);sourceTimer=setTimeout(()=>loadSource(),180)})
function showEvidence(data) {q('evidence').textContent=JSON.stringify(data,null,2)}
function showMatches(features) {q('matches').replaceChildren();for(const f of features){const b=node('button',`${f.layer} ${f.properties?.CODE||f.properties?.HANDLE||f.id}`);b.onclick=()=>selectBusiness(f);q('matches').append(b)}}
function assetLinks(record){q('source-assets').replaceChildren();const p=record?.properties||{};for(const key of ['asset_paths','assets','native_assets','embedded_assets','source_assets'])for(const item of Array.isArray(p[key])?p[key]:[]){let path=typeof item==='string'?item:item.path;if(!path||path.includes('..'))continue;if(key==='source_assets')path='audit/source_evidence/'+path;const a=node('a',item.name||path,{href:base+'/files/'+path,target:'_blank',rel:'noreferrer'});q('source-assets').append(a);if(item.kind==='RASTER_PREVIEW')q('source-assets').append(node('img',null,{src:a.href,alt:'原 DWG 内嵌内容预览',loading:'lazy'}))}}
function selectSource(f) {
  selectionGeneration++
  sourceSelected.clearLayers();businessSelected.clearLayers();if(f.geometry)featureLayer(f,true,true).addTo(sourceSelected)
  const ids=sourceBusinessIds(f),matched=(state.preview?.features||business).filter(b=>ids.includes(b.id))
  for(const b of matched)if(b.geometry)featureLayer(b,true).addTo(businessSelected)
  if(matched.length)fitBounds(businessMap,boundsOf(matched),20)
  showMatches(matched);showEvidence({source_sha256:meta.source_sha256,source:f,business:matched.map(b=>({id:b.id,layer:b.layer,properties:b.properties,source_occurrence_ids:b.source_occurrence_ids}))});assetLinks(f)
}
async function selectBusiness(f) {
  const selection=++selectionGeneration
  sourceSelected.clearLayers();businessSelected.clearLayers();if(f.geometry)featureLayer(f,true).addTo(businessSelected)
  showMatches([f]);showEvidence({source_sha256:meta.source_sha256,business:f});q('source-assets').replaceChildren()
  try{const ids=f.source_occurrence_ids||[],handles=f.source_handles||[];if(!ids.length&&!handles.length){status('该派生对象没有可直接定位的源实例；字段依据仍保留。');return}
    const params=new URLSearchParams({limit:'2000',...(ids.length?{occurrence_ids:ids.join(',')}:{handles:handles.join(',')})});const res=await api('/source?'+params);if(selection!==selectionGeneration)return
    const model=res.features.filter(s=>s.properties.layout==='Model'),matched=model.length?model:res.features;if(!matched.length){status('未找到对应源实例，请检查字段来源记录。');return}
    q('layout').value=matched[0].properties.layout;for(const s of matched)if(s.geometry)featureLayer(s,true,true).addTo(sourceSelected)
    fitBounds(sourceMap,boundsOf(matched),5);showEvidence({source_sha256:meta.source_sha256,business:f,sources:matched});assetLinks(matched[0])
  }catch(e){status(e.message,true)}
}
function basemap(){if(tile){businessMap.removeLayer(tile);tile=null}if(q('basemap').value==='none'){q('map-status').textContent='底图已关闭，显示实际成果坐标。';return}const sat=q('basemap').value==='satellite';tile=L.tileLayer(sat?'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}':'https://tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:22,maxNativeZoom:19,attribution:sat?'Tiles © Esri, Maxar, Earthstar Geographics':'© OpenStreetMap contributors'}).addTo(businessMap);tile.on('tileload',()=>q('map-status').textContent='定位底图已加载；底图参照不是测量验收。');tile.on('tileerror',()=>q('map-status').textContent='部分底图加载失败，原图和成果仍可查看。')}
function pointInput(p,key,type='text'){const input=node('input',null,{value:p[key]??'',type,ariaLabel:`${p.id} ${key}`});if(key==='id')input.className='id-input';if(key==='evidence')input.className='evidence-input';input.oninput=()=>{p[key]=input.value;changed()};return input}
function pointSelect(p,key,options){const s=node('select',null,{ariaLabel:`${p.id} ${key}`});for(const [v,t]of options)s.add(new Option(t,v));s.value=p[key]||options[0][0];s.onchange=()=>{p[key]=s.value;changed()};return s}
function renderPoints(){q('points').replaceChildren();state.points.forEach((p,i)=>{const tr=node('tr'),identity=node('td');identity.append(pointInput(p,'id'),pointSelect(p,'role',[['control','控制点'],['check','独立检查']]));tr.append(identity)
  for(const k of ['source_x','source_y','target_x','target_y']){const td=node('td');td.append(pointInput(p,k,'number'));tr.append(td)}
  const proof=node('td');proof.append(pointSelect(p,'reference_kind',[['other','其他依据'],['survey','测量成果'],['basemap','底图参考']]),pointInput(p,'evidence'));tr.append(proof)
  const select=node('td');for(const [side,text]of [['source','点选原图'],['target','点选地图']]){const b=node('button',text);b.onclick=()=>{if(side==='source'&&q('layout').value!=='Model'){status('配准取点请切换 Model 布局；纸空间坐标不能当作现场坐标。',true);return}pick={i,side};q('pick-status').textContent=`正在为 ${p.id} 取${side==='source'?'原生 CAD':'底图参考'}坐标，请点击${side==='source'?'左侧原图':'右侧地图'}。`;tr.classList.add('active-pick')};select.append(b)}tr.append(select)
  const remove=node('td'),del=node('button','移除');del.onclick=()=>{state.points.splice(i,1);pick=null;changed();renderPoints()};remove.append(del);tr.append(remove);q('points').append(tr)
});buttons();pointMarkers()}
function acceptSource(latlng,f){if(busy||!pick||q('layout').value!=='Model'||f?.properties.layout&&f.properties.layout!=='Model')return;const p=state.points[pick.i];p.source_x=latlng.lng;p.source_y=latlng.lat;p.source_sha256=meta.source_sha256;if(f)p.source_occurrence_id=f.id;pick=null;changed();renderPoints();q('pick-status').textContent='原图坐标已记录；请补充对应目标坐标与来源。'}
sourceMap.on('click',e=>{if(pick?.side==='source')acceptSource(e.latlng)})
businessMap.on('click',async e=>{if(busy||pick?.side!=='target')return;const index=pick.i;pick=null;await action(async()=>{const p=state.points[index],r=await api('/point',{method:'POST',body:JSON.stringify({longitude:e.latlng.lng,latitude:e.latlng.lat,target_crs:q('target-crs').value})});Object.assign(p,r,{reference_kind:'basemap',target_longitude:e.latlng.lng,target_latitude:e.latlng.lat,evidence:`${q('basemap').value} 底图人工取点；非测量成果`});changed();renderPoints();q('pick-status').textContent='底图参考点已记录，已明确标为非测量成果。'})})
function pointMarkers(){sourcePoints.clearLayers();targetPoints.clearLayers();for(const p of state.points){const color=p.role==='check'?'#8d478b':'#16875f';if(p.source_x!==''&&p.source_y!==''&&Number.isFinite(+p.source_x)&&Number.isFinite(+p.source_y))L.circleMarker([+p.source_y,+p.source_x],{radius:6,color}).bindTooltip(node('span',p.id),{permanent:true}).addTo(sourcePoints);if(Number.isFinite(p.target_latitude)&&Number.isFinite(p.target_longitude))L.circleMarker([p.target_latitude,p.target_longitude],{radius:6,color}).bindTooltip(node('span',p.id),{permanent:true}).addTo(targetPoints)}}
function showReport(){q('residuals').replaceChildren();const r=state.report;q('report').textContent=r?JSON.stringify(r,null,2):'';if(!r){q('fit-status').textContent='尚无本点表的拟合结果。';return}q('fit-status').textContent=`${r.status} · 控制 RMSE ${r.control_statistics?.rmse_m?.toFixed(4)??'—'} m · 独立检查 RMSE ${r.check_statistics?.rmse_m?.toFixed(4)??'—'} m · ${r.warnings?.join('；')||'检查点范围通过，仍需核实点的真实来源'}`;for(const p of r.points||[]){const tr=node('tr');if(p.residual_m>r.tolerance_m)tr.className='bad';for(const v of [p.id,p.role,p.residual_x_m?.toFixed(4),p.residual_y_m?.toFixed(4),p.residual_m?.toFixed(4),p.inside_control_hull?'是':'否'])tr.append(node('td',v??'—'));q('residuals').append(tr)}}
function renderVersions(versions=[]){q('versions').replaceChildren();for(const v of versions){const row=node('div',null,{className:'version-row'}),c=v.comparison||{};row.append(node('a',`${v.selected?'当前交付 · ':''}${v.id.slice(0,8)}`,{href:absolute(v.api_base)+'/ui'}));row.append(node('p',`${c.target_crs||'配准版本'} · ${c.feature_count??'—'} 个要素 · 检查 RMSE ${c.check_statistics?.rmse_m?.toFixed(4)??'—'} m · QGIS ${v.qgis_passed?'通过':'未通过或未生成'}`));if(v.qgis_passed&&!v.selected&&!meta.registration_applied){const b=node('button','采用此版本');b.onclick=()=>action(()=>adopt(v.id));row.append(b)}q('versions').append(row)}}
async function refreshHandover(){handover=await api('/handover');q('flow-stages').replaceChildren();for(const stage of handover.stages){const item=node('li');item.append(node('strong',stage.label),node('span',stage.status));q('flow-stages').append(item)}q('next-message').textContent=handover.next_action.message;const labels={inspect:'审阅对象与证据',fit:'拟合并检查',registration:'修改配准点表',preview:'预览配准',apply:'生成独立交付',versions:'比较交付版本',download:'下载当前交付',parent:'返回父版比较'};q('next-action').textContent=labels[handover.next_action.id]||'查看流程';q('selected-open').href=absolute(handover.selected.api_base)+'/ui';q('selected-download').href=absolute(handover.selected.bundle);q('restore-parent').hidden=!handover.selection.version_id;renderVersions(handover.versions);buttons()}
async function adopt(versionId){if(state.dirty)throw Error('请先保存点表或重读已保存状态');await api('/adopt',{method:'POST',body:JSON.stringify({version_id:versionId,expected_selection_revision:handover.selection.revision,binding_sha256:meta.binding_sha256})});status(versionId?'已采用此版本；下载入口已切换，父版保留。':'已恢复原转换版本。')}
q('restore-parent').onclick=()=>action(()=>adopt(null));
q('next-action').onclick=()=>{const id=handover.next_action.id;if(id==='fit')return action(fit);if(id==='preview')return action(preview);if(id==='apply')return action(apply);if(id==='download'){location.href=absolute(handover.selected.bundle);return}if(id==='parent'){location.href=absolute(meta.parent.api_base)+'/ui';return}q(id==='registration'?'registration':id==='versions'?'versions':'evidence').scrollIntoView({behavior:'smooth',block:'center'})};
async function reloadState(){const r=await api('/state');state={...r,points:r.points||[],dirty:false,preview:null};q('target-crs').value=r.target_crs||'';q('method').value=r.method||'similarity';q('tolerance').value=r.tolerance_m??'';renderPoints();if(meta.registration_applied){for(const input of q('points').querySelectorAll('input,select,button'))input.disabled=true;for(const id of ['target-crs','method','tolerance','import'])q(id).disabled=true;}drawBusiness();showReport();renderVersions(r.versions||meta.versions);status('已重新读取服务端点表；当前几何仍为父版。')}
async function save(){const payload={expected_revision:state.revision,source_sha256:meta.source_sha256,binding_sha256:meta.binding_sha256,points:state.points.map(p=>({...p,source_sha256:p.source_sha256||meta.source_sha256})),source_crs:'LOCAL',target_crs:q('target-crs').value.trim(),tolerance_m:q('tolerance').value.trim()?Number(q('tolerance').value):null,method:q('method').value};const r=await api('/state',{method:'PUT',body:JSON.stringify(payload)});state={...r,points:r.points||[],dirty:false,preview:null};renderPoints();showReport();status('点表已保存。旧拟合与预览不再用于交付。')}
async function fit(){if(state.dirty)await save();const r=await api('/fit',{method:'POST',body:JSON.stringify({expected_revision:state.revision,binding_sha256:meta.binding_sha256})});state={...state,...r,dirty:false,preview:null};showReport();buttons();status('拟合完成：检查点独立计算，未删除异常点。')}
async function preview(){const r=await api('/preview',{method:'POST',body:JSON.stringify({expected_revision:state.revision,binding_sha256:meta.binding_sha256,report_sha256:state.report.report_sha256})});state.preview=r;drawBusiness();fitBounds(businessMap,boundsOf(r.features),18);buttons();status('正在显示独立配准预览；原件和父版交付未修改。')}
async function apply(){if(!previewIsCurrent(state))throw Error('预览已过期，请重新拟合和预览');status('正在生成独立版本并验证 QGIS，请稍候…');const r=await api('/apply',{method:'POST',body:JSON.stringify({expected_revision:state.revision,binding_sha256:meta.binding_sha256,report_sha256:state.report.report_sha256,preview_sha256:state.preview.preview_sha256})});const v=r.version;renderVersions([v,...(meta.versions||[])]);status(`新版本 ${v.id} 已生成；父版保留，工程批准仍待人工复核。`);state.preview=null;drawBusiness();await reloadState()}
function download(name,data){const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'})),a=node('a',null,{href:url,download:name});a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}
for(const layer of Object.keys(colors)){const label=node('label'),input=node('input',null,{type:'checkbox',checked:true});input.onchange=()=>{input.checked?hidden.delete(layer):hidden.add(layer);drawBusiness()};label.append(input,node('span',layer));label.style.color=colors[layer];q('layers').append(label)}
q('layout').onchange=()=>{pick=null;q('pick-status').textContent='布局已切换，取点已取消。';sourceSearch='';q('search').value='';sourceSelected.clearLayers();fitBounds(sourceMap,meta.layout_bounds?.[q('layout').value],4);loadSource()}
q('find').onclick=()=>loadSource(false,{q:q('search').value.trim()});q('search').onkeydown=e=>{if(e.key==='Enter')q('find').click()}
q('source-more').onclick=()=>loadSource(true);q('fit-network').onclick=fitNetwork;q('fit-source').onclick=()=>fitBounds(sourceMap,meta.layout_bounds?.[q('layout').value],4)
q('basemap').onchange=basemap;q('pane').onchange=()=>{q('maps').dataset.pane=q('pane').value;sourceMap.invalidateSize();businessMap.invalidateSize()}
q('add-point').onclick=()=>{let n=state.points.length+1;while(state.points.some(p=>p.id==='P'+n))n++;state.points.push({id:'P'+n,role:'control',reference_kind:'other',evidence:'',source_x:'',source_y:'',target_x:'',target_y:'',source_sha256:meta.source_sha256});changed();renderPoints()}
for(const id of ['tolerance','method'])q(id).onchange=changed
q('target-crs').onchange=()=>{pick=null;for(const p of state.points){p.target_x='';p.target_y='';delete p.target_longitude;delete p.target_latitude;delete p.target_crs;}changed();renderPoints();status('目标 CRS 已修改；旧目标坐标已清空，请按新投影重新填写。')}
q('save').onclick=()=>action(save);q('fit').onclick=()=>action(fit);q('preview').onclick=()=>action(preview);q('apply').onclick=()=>action(apply);q('reload-state').onclick=()=>action(reloadState)
q('clear-preview').onclick=()=>{state.preview=null;drawBusiness();buttons();status('已返回父版几何，保存的点表保留。')}
q('export-points').onclick=()=>download('FiberWeave-control-points.json',{source_sha256:meta.source_sha256,target_crs:q('target-crs').value,method:q('method').value,tolerance_m:q('tolerance').value,points:state.points})
q('import').onchange=()=>action(async()=>{const file=q('import').files[0];if(!file)return;const text=await file.text(),format=file.name.split('.').pop();const imported=parsePoints(text,format,meta.source_sha256);if(format.toLowerCase()==='json'){const header=JSON.parse(text.replace(/^\uFEFF/,''));if(header.target_crs)q('target-crs').value=header.target_crs;if(['similarity','affine'].includes(header.method))q('method').value=header.method;if(header.tolerance_m!=null)q('tolerance').value=header.tolerance_m;}state.points=imported;pick=null;changed();renderPoints();status('点表已导入，尚未保存。请核对来源和控制／检查角色。')})
q('drawing').onchange=()=>{if(state.dirty){status('请先保存点表或重读已保存状态，再切换图纸。',true);q('drawing').value=base;return}location.href=q('drawing').value+'/ui'}
window.addEventListener('beforeunload',e=>{if(state.dirty){e.preventDefault();e.returnValue=''}})
async function start(){try{meta=await api();const expected=new URLSearchParams(location.search).get('expected_source');if(expected&&expected!==meta.source_sha256)throw Error('原件 SHA256 与交付入口不匹配');q('title').textContent=meta.title;q('binding').textContent=`原件 SHA256 ${meta.source_sha256} · 来源索引 ${meta.source_index_sha256} · ${meta.phase||'当前作业'} · ${meta.source_count} 个来源实例`;q('original').href=absolute(meta.artifacts.original_cad)||base+'/files/audit/source_evidence/original.dwg';q('workflow').href=base+'/files/workflow.html';q('bundle').href=base+'/bundle';if(meta.parent){q('parent').hidden=false;q('parent').href=absolute(meta.parent.api_base)+'/ui'}
  q('coordinate-note').textContent=meta.coordinate_note||'无独立测量核验记录。';
  const registration=meta.geodata_transform?.source_reference_registration;
  q('coordinate-report').textContent=JSON.stringify(registration?{status:registration.status,shift_m:registration.shift_m,fit_rmse_m:registration.fit_rmse_m,independent_check_count:registration.independent_check_count,absolute_accuracy_verified:false,matches:registration.matches,rejected:registration.rejected}:meta.coordinate_evidence||{},null,2);
  if(registration?.applied){q('coordinate-note').textContent+=' 已使用源图命名坐标修正；拟合残差不是独立测量精度。';}
  if(meta.coordinate_evidence?.declared_local_crs?.length)q('coordinate-diagnostics').open=true;
  for(const name of Object.keys(meta.layouts))q('layout').add(new Option(`${name} (${meta.layouts[name]})`,name));q('layout').value='Model';
  const data=await api('/business');business=data.features;drawBusiness();basemap();fitNetwork();await loadSource();await reloadState();
  q('artifacts').replaceChildren();for(const [name,path]of Object.entries(meta.artifacts||{}))if(typeof path==='string')q('artifacts').append(node('a',name,{href:absolute(path),target:'_blank',rel:'noreferrer'}))
  try{const response=await fetch(prefix+'/delivery-review/catalog');if(response.ok){const list=await response.json();q('drawing').replaceChildren();for(const item of Array.isArray(list)?list:list.items||[])q('drawing').add(new Option(item.title||item.id,absolute(item.api_base)));if(![...q('drawing').options].some(o=>o.value===base))q('drawing').add(new Option(meta.title,base));q('drawing').value=base}}catch{/* Current delivery remains usable without a corpus catalog. */}
  await refreshHandover();busy=false;buttons();status('原件、完整来源索引与实际 GIS 已绑定。可逐对象审阅，或补充控制／检查点。')
}catch(error){status('审阅加载失败：'+error.message,true)}}
buttons();start()

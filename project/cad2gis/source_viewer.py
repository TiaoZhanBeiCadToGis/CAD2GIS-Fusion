"""Portable coordinate-evidence browser; native DXF replay supplies CAD appearance."""
import json
from pathlib import Path


def write_viewer(directory,index,dimensions,lengths):
    payload=json.dumps(dict(index=index,dimensions=dimensions,lengths=lengths),ensure_ascii=False,allow_nan=False).replace('<','\\u003c')
    page='''<!doctype html><meta charset="utf-8"><title>FiberWeave 来源证据</title>
<style>body{font:15px system-ui;color:#173044;background:#f4f6f8;margin:22px}header{display:flex;gap:10px;align-items:center;flex-wrap:wrap}input,select,button{padding:9px;border:1px solid #b4c4cf;border-radius:5px}main{display:grid;grid-template-columns:2fr 1fr;gap:16px;margin-top:16px}svg{background:white;width:100%;height:65vh;border:1px solid #ccd6dc}pre{white-space:pre-wrap;overflow:auto;max-height:65vh;font:12px ui-monospace}#message{margin:12px 0}small{color:#536575}</style>
<h1>原图坐标与标注证据</h1><p>输入源 HANDLE 定位，点击图元查看来源。此页显示简化坐标几何；字体、复杂块和原始图形外观请在 QGIS 的“原图证据与校准”面板回放 DXF。</p>
<header><input id="handles" placeholder="源 HANDLE，例如 11187 或 12945"><select id="spaces"></select><button id="find">定位证据</button><button id="all">当前布局全图</button><button id="dims">标注长度清单</button><button id="lens">业务线长度证据</button></header>
<div id="message"></div><main><svg id="canvas" xmlns="http://www.w3.org/2000/svg"></svg><aside><div id="assets"></div><pre id="details"></pre></aside></main>
<small>原图和自动关联不等同于实测或工程批准。控制点未提供时保持待校准。块定义局部坐标不冒充布局/GIS 坐标。</small>
<script id="data" type="application/json">PAYLOAD</script><script>
const data=JSON.parse(document.getElementById('data').textContent),records=data.index.records;
const q=id=>document.getElementById(id), ns='http://www.w3.org/2000/svg';
for(const name of Object.keys(data.index.layout_counts)){const o=document.createElement('option');o.value=name;o.textContent=name;q('spaces').append(o)}q('spaces').value='Model';
function details(v){q('details').textContent=JSON.stringify(v,null,2);q('assets').replaceChildren();const seen=new Set();
for(const r of (Array.isArray(v)?v:[v]))for(const a of r.source_assets||[]){if(seen.has(a.path))continue;seen.add(a.path);
const link=document.createElement('a');link.href=a.path;link.target='_blank';link.rel='noopener';link.textContent=`${a.kind} · ${a.path.split('/').pop()}`;
const line=document.createElement('p');line.append(link);q('assets').append(line);if(a.kind==='RASTER_PREVIEW'){const img=document.createElement('img');img.src=a.path;img.alt='从原始嵌入内容解码的预览';img.style.maxWidth='100%';link.append(img)}}}
function el(tag,attrs){const e=document.createElementNS(ns,tag);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,v);return e}
function geometry(r){return r.wcs_error?null:r.geometry_wcs||(!r.insert_chain?.length?r.geometry:null)}
function points(g){if(!g)return [];if(g.type==='GeometryCollection')return g.geometries.flatMap(points);let values=g.coordinates;while(values.length&&Array.isArray(values[0][0]))values=values.flat();return g.type==='Point'?[values]:values}
function bounds(g){const p=points(g);if(!p.length)return null;return p.reduce((b,v)=>[Math.min(b[0],v[0]),Math.min(b[1],v[1]),Math.max(b[2],v[0]),Math.max(b[3],v[1])],[Infinity,Infinity,-Infinity,-Infinity])}
function draw(full=false){let ids=new Set(full?[]:q('handles').value.toUpperCase().split(/[ ,;]+/).filter(Boolean)),all=records.filter(r=>r.layout===q('spaces').value),hits=all.filter(r=>ids.has(r.handle));
let selected=r=>ids.has(r.handle)||(r.insert_chain||[]).some(h=>ids.has(h));let rows=all.map(r=>({record:r,geometry:geometry(r),bounds:bounds(geometry(r))})).filter(r=>r.bounds),focus=ids.size?rows.filter(r=>selected(r.record)):rows;
if(!focus.length){q('canvas').replaceChildren();q('message').textContent='未找到可定位的坐标；请核对 HANDLE/布局，或在 QGIS 回放所属块。';details(hits);return}
let b=focus.reduce((b,r)=>[Math.min(b[0],r.bounds[0]),Math.min(b[1],r.bounds[1]),Math.max(b[2],r.bounds[2]),Math.max(b[3],r.bounds[3])],[Infinity,Infinity,-Infinity,-Infinity]);let pad=Math.max(10,(b[2]-b[0])*.12,(b[3]-b[1])*.12);b=[b[0]-pad,b[1]-pad,b[2]+pad,b[3]+pad];
const svg=q('canvas');svg.replaceChildren();svg.setAttribute('viewBox',`0 0 ${b[2]-b[0]} ${b[3]-b[1]}`);let size=(b[2]-b[0])/250;
function render(g,r,text){if(!g)return;if(g.type==='GeometryCollection'){for(const part of g.geometries)render(part,r);return}
if(g.type.startsWith('Multi')){for(const coordinates of g.coordinates)render({type:g.type.slice(5),coordinates},r);return}let e,active=selected(r);
if(g.type==='Point'){e=el('circle',{cx:g.coordinates[0]-b[0],cy:b[3]-g.coordinates[1],r:size*(active?1.7:.6),fill:active?'#c93532':'#16738c'});if(text){let t=el('text',{x:g.coordinates[0]-b[0]+size,y:b[3]-g.coordinates[1]-size,'font-size':size*3,fill:'#293a46'});t.textContent=text;svg.append(t)}}
else if(g.type==='LineString'){e=el('polyline',{points:g.coordinates.map(p=>`${p[0]-b[0]},${b[3]-p[1]}`).join(' '),fill:'none',stroke:active?'#c93532':'#6c8e9e','stroke-width':size*(active ? .8 : .3)})}
else if(g.type==='Polygon'){e=el('path',{d:g.coordinates.map(ring=>ring.map((p,i)=>`${i?'L':'M'}${p[0]-b[0]},${b[3]-p[1]}`).join(' ')+' Z').join(' '),fill:'none',stroke:active?'#c93532':'#6c8e9e','stroke-width':size*(active ? .8 : .3)})}
if(e){e.style.cursor='pointer';e.dataset.occurrence=r.occurrence_id;e.addEventListener('click',()=>{q('handles').value=r.handle;details(r)});svg.append(e)}}
for(const row of rows){if(row.bounds[2]<b[0]||row.bounds[0]>b[2]||row.bounds[3]<b[1]||row.bounds[1]>b[3])continue;const r=row.record;
if(r.components?.length){for(const c of r.components)render(c.geometry_wcs,r,c.text)}else render(row.geometry,r,r.text)}
q('message').textContent=`来源 SHA256 ${data.index.source_sha256} · ${hits.length} 个查询实例 · 坐标系 ${data.index.source_crs||'未知'}`;details(ids.size?hits:{layout:q('spaces').value,record_count:all.length,limitations:data.index.limitations})}
q('find').onclick=()=>draw();q('all').onclick=()=>draw(true);q('spaces').onchange=()=>draw(true);q('dims').onclick=()=>details(data.dimensions);q('lens').onclick=()=>details(data.lengths);draw(true);
</script>'''
    path=Path(directory)/'index.html';path.write_text(page.replace('PAYLOAD',payload),encoding='utf-8');return path

import test from 'node:test'
import assert from 'node:assert/strict'
import { parsePoints, previewIsCurrent, sourceBusinessIds, sourceQuery } from '../../project/cad2gis/static/delivery_review/workspace-model.mjs'

test('control CSV preserves quoted evidence and enforces source binding', () => {
  const csv = 'id,role,source_x,source_y,target_x,target_y,evidence,source_sha256\r\nP1,control,1,2,3,4,"survey, sheet ""A""",abc\r\n'
  assert.equal(parsePoints(csv, 'csv', 'ABC')[0].evidence, 'survey, sheet "A"')
  assert.throws(() => parsePoints(csv, 'csv', 'wrong'), /source|原件/i)
})
test('control import refuses nonfinite and duplicate identifiers instead of coercing them', () => {
  const p = {id:'P1',role:'check',source_x:1,source_y:2,target_x:3,target_y:4,evidence:'survey'}
  assert.throws(() => parsePoints(JSON.stringify([p,p]), 'json', 'abc'), /duplicate|重复/i)
  assert.throws(() => parsePoints(JSON.stringify([{...p,target_x:'NaN'}]), 'json', 'abc'), /finite|坐标/i)
})
test('review edits invalidate a fitted preview even if its visible geometry remains', () => {
  const state = {revision:3,dirty:false,report:{report_sha256:'r'},preview:{revision:3,report_sha256:'r',preview_sha256:'p'}}
  assert.equal(previewIsCurrent(state),true)
  assert.equal(previewIsCurrent({...state,dirty:true}),false)
  assert.equal(previewIsCurrent({...state,revision:4}),false)
})
test('source linkage uses occurrence identity and preserves multiple derived outputs', () => {
  const source={id:'Model:A:B',properties:{handle:'B',business_ids:['CABLE:1','CABLE:2']}}
  assert.deepEqual(sourceBusinessIds(source),['CABLE:1','CABLE:2'])
  assert.deepEqual(sourceBusinessIds({id:'Model:A:B',properties:{handle:'B'}}),[])
})

test('document-level source SHA cannot be discarded by importing unbound rows', () => {
  const p={id:'P1',role:'check',source_x:1,source_y:2,target_x:3,target_y:4,evidence:'survey'}
  assert.throws(()=>parsePoints(JSON.stringify({source_sha256:'foreign',points:[p]}),'json','current'),/原件|source/i)
})

test('search pagination retains the same query instead of changing to viewport rows', () => {
  const params=sourceQuery({layout:'Model',query:'POLE',offset:2000,bbox:[0,0,10,10]})
  assert.equal(params.get('q'),'POLE')
  assert.equal(params.get('offset'),'2000')
  assert.equal(params.has('bbox'),false)
})

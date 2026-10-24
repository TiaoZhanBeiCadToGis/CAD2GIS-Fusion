import assert from 'node:assert/strict'
import test from 'node:test'

import {
  buildTopologyHierarchy,
  buildTopologyTree,
  capacityBuckets,
  capacityLedgerGroups,
  filterQualityIssues,
  fibreCellState,
  focusedTopologyEdges,
} from './fibreTopology.js'


test('unknown usage never becomes available', () => {
  const buckets = capacityBuckets({
    capacity: 24,
    used_count: null,
    available_confirmed_count: null,
    unknown_count: null,
  })
  assert.equal(buckets.unknown, 24)
  assert.equal(buckets.availableConfirmed, null)
})


test('tree keeps overlapping cables as separate edges', () => {
  const tree = buildTopologyTree({
    edges: [
      { cable_code: 'C1006', origin: 'SITE', extremity: 'BPE-1', infrastructure_code: 'I1' },
      { cable_code: 'C1008', origin: 'SITE', extremity: 'BPE-2', infrastructure_code: 'I1' },
      { cable_code: 'C1010', origin: 'SITE', extremity: 'BPE-3', infrastructure_code: 'I1' },
    ],
  })
  assert.deepEqual(tree.edges.map((edge) => edge.code), ['C1006', 'C1008', 'C1010'])
  assert.equal(tree.corridors.I1.length, 3)
})


test('unknown and conflict fibres are never styled as available', () => {
  assert.equal(fibreCellState({ service_state: 'UNKNOWN', certainty: 'UNKNOWN' }).tone, 'unknown')
  assert.equal(fibreCellState({ service_state: 'AVAILABLE_CONFIRMED', certainty: 'CONFLICT' }).tone, 'conflict')
  assert.equal(fibreCellState({ service_state: 'AVAILABLE_CONFIRMED', certainty: 'CONFIRMED' }).tone, 'available')
})


const reviewOverview = {
  edges: [
    { edge_id: 'e1', cable_code: 'C1006', origin: 'JAD-MAR-0001', extremity: 'BPE-1006', ref_pm: 'JAD-MAR-0001' },
    { edge_id: 'e2', cable_code: 'C0001', origin: 'BPE-1006', extremity: 'PBO-0001', ref_pm: 'JAD-MAR-0001' },
    { edge_id: 'e3', cable_code: 'C0002', origin: 'PBO-0001', extremity: 'PBO-0002', ref_pm: 'JAD-MAR-0001' },
    { edge_id: 'e4', cable_code: 'C2001', origin: 'JAD-MAR-0002', extremity: 'BPE-2001', ref_pm: 'JAD-MAR-0002' },
  ],
}


test('hierarchy follows PM to BPE to PBO without flattening downstream devices', () => {
  const hierarchy = buildTopologyHierarchy(reviewOverview, 'JAD-MAR-0001')

  assert.equal(hierarchy.length, 1)
  assert.equal(hierarchy[0].kind, 'PM')
  assert.equal(hierarchy[0].children[0].cableCode, 'C1006')
  assert.equal(hierarchy[0].children[0].node.kind, 'BPE')
  assert.equal(hierarchy[0].children[0].node.children[0].node.kind, 'PBO')
  assert.equal(hierarchy[0].children[0].node.children[0].node.children[0].node.code, 'PBO-0002')
})


test('hierarchy does not duplicate a PM subtree through an incoming transport chain', () => {
  const hierarchy = buildTopologyHierarchy({
    edges: [
      ...reviewOverview.edges,
      { edge_id: 'transport', cable_code: 'CTR1002', origin: 'EXTERNAL-NODE', extremity: 'JAD-MAR-0001' },
    ],
  })

  assert.deepEqual(hierarchy.map((node) => node.code), ['JAD-MAR-0001', 'JAD-MAR-0002'])
})


test('focused graph keeps the selected cable and one-hop physical context only', () => {
  const focused = focusedTopologyEdges(reviewOverview.edges, 'C0001', 1)
  assert.deepEqual(focused.map((edge) => edge.cable_code), ['C0001', 'C0002', 'C1006'])
  assert.equal(focused.some((edge) => edge.cable_code === 'C2001'), false)
})


test('dual capacity ledger keeps service and connection meanings separate', () => {
  const groups = capacityLedgerGroups({
    capacity: 24,
    service: { in_service_count: 10, reserved_count: 2, available_confirmed_count: 0, not_applicable_count: 0, unknown_count: 12, coverage_ratio: 0.5 },
    connection: { unconnected_count: 12, passage_count: 4, spliced_count: 8, terminated_count: 0, stored_count: 0, unknown_count: 0, coverage_ratio: 1 },
  })

  assert.equal(groups[0].title, 'Service usage ledger')
  assert.deepEqual(groups[0].rows.map((row) => [row.label, row.value]), [
    ['In service', 10], ['Reserved', 2], ['Confirmed available', 0], ['Not applicable', 0], ['Unknown', 12],
  ])
  assert.equal(groups[1].title, 'Physical connection ledger')
  assert.equal(groups[1].rows.find((row) => row.key === 'passage').value, 4)
})


test('issue queue filters by severity, object kind, code and design blocking', () => {
  const issues = [
    { issue_id: '1', severity: 'ERROR', object_kind: 'CABLE', code: 'SERVICE_LEDGER_UNBALANCED', blocks_design: true },
    { issue_id: '2', severity: 'WARNING', object_kind: 'BOITE', code: 'NB_SPLICES_MISMATCH', blocks_design: false },
  ]
  assert.deepEqual(filterQualityIssues(issues, { severity: 'ERROR', blocksDesign: true }).map((item) => item.issue_id), ['1'])
  assert.deepEqual(filterQualityIssues(issues, { objectKind: 'BOITE', code: 'NB_SPLICES_MISMATCH' }).map((item) => item.issue_id), ['2'])
})

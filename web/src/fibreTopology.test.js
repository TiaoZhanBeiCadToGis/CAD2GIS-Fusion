import assert from 'node:assert/strict'
import test from 'node:test'

import { buildTopologyTree, capacityBuckets, fibreCellState } from './fibreTopology.js'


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

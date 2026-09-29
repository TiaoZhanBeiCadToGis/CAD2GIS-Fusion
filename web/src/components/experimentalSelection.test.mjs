import test from 'node:test'
import assert from 'node:assert/strict'
import { selectCandidatesInRect, screenRectToWorld } from './experimentalSelection.js'

const line = (candidateId, coordinates) => ({
  type: 'Feature',
  properties: { candidate_id: candidateId },
  geometry: { type: 'LineString', coordinates },
})

test('crossing line selected even if both endpoints are outside', () => {
  const features = [line('cross', [[-5, 5], [15, 5]]), line('away', [[-5, 12], [15, 12]])]
  assert.deepEqual(selectCandidatesInRect(features, { x1: 0, y1: 0, x2: 10, y2: 10 }, [], 'replace'), ['cross'])
})

test('add and subtract multiple boxes retain other selections', () => {
  const features = [line('a', [[0, 0], [2, 2]]), line('b', [[8, 8], [10, 10]])]
  const first = selectCandidatesInRect(features, { x1: -1, y1: -1, x2: 3, y2: 3 }, [], 'replace')
  const both = selectCandidatesInRect(features, { x1: 7, y1: 7, x2: 11, y2: 11 }, first, 'add')
  assert.deepEqual(first, ['a'])
  assert.deepEqual(both, ['a', 'b'])
  assert.deepEqual(selectCandidatesInRect(features, { x1: -1, y1: -1, x2: 3, y2: 3 }, both, 'subtract'), ['b'])
})

test('invalid zero-length and non-finite geometry is ignored', () => {
  const features = [
    line('zero', [[1, 1], [1, 1]]),
    line('nan', [[NaN, 1], [2, 2]]),
    line('missing', []),
    { type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: [[0, 0], [1, 1]] } },
  ]
  assert.deepEqual(selectCandidatesInRect(features, { x1: 0, y1: 0, x2: 3, y2: 3 }, [], 'replace'), [])
})

test('world-coordinate rectangle is zoom invariant', () => {
  const features = [line('one', [[6, 6], [8, 8]])]
  const full = screenRectToWorld({ x1: 50, y1: 50, x2: 90, y2: 90 },
    { left: 0, top: 0, width: 100, height: 100 }, { x: 0, y: 0, width: 10, height: 10 })
  const zoomed = screenRectToWorld({ x1: 0, y1: 0, x2: 160, y2: 160 },
    { left: 0, top: 0, width: 200, height: 200 }, { x: 5, y: 5, width: 5, height: 5 })
  assert.deepEqual(full, zoomed)
  assert.deepEqual(selectCandidatesInRect(features, full, [], 'replace'), ['one'])
  assert.deepEqual(selectCandidatesInRect(features, zoomed, [], 'replace'), ['one'])
})

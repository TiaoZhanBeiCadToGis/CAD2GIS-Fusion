import test from 'node:test'
import assert from 'node:assert/strict'
import { canConvert } from './drawingInspection.js'

test('conversion requires completed inspection, including after input changes', () => {
  for (const phase of ['idle', 'reading', 'error']) {
    assert.equal(canConvert({ hasInput: true, phase }), false)
  }
  assert.equal(canConvert({ hasInput: true, phase: 'ready' }), true)
  assert.equal(canConvert({ hasInput: false, phase: 'ready' }), false)
  assert.equal(canConvert({ hasInput: true, phase: 'ready', submitting: true }), false)
  assert.equal(canConvert({ hasInput: true, phase: 'ready', offline: true }), false)
})

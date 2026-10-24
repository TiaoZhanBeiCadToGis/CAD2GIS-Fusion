import assert from 'node:assert/strict'
import test from 'node:test'

import {
  canOpenTopology,
  topologyStatusPresentation,
  validateTopologySelection,
} from './topologyProject.js'


function namedFile(name, size = 128) {
  return { name, size }
}


test('topology intake reports every missing evidence role', () => {
  const result = validateTopologySelection({})

  assert.equal(result.valid, false)
  assert.deepEqual(Object.keys(result.errors), [
    'gis',
    'routes_optiques',
    'plans_de_boite',
    'plan_de_baie',
    'synoptique',
  ])
  assert.match(result.errors.plan_de_baie, /Rack termination plan/)
})


test('topology intake enforces role formats and rejects duplicate filenames', () => {
  const wrongFormat = validateTopologySelection({
    gis: namedFile('network.xlsx'),
    routes_optiques: namedFile('routes.csv'),
    plans_de_boite: namedFile('boites.xlsx'),
    plan_de_baie: namedFile('baie.xlsx'),
    synoptique: namedFile('synoptique.xlsx'),
  })
  assert.match(wrongFormat.errors.gis, /ZIP|GPKG/)
  assert.match(wrongFormat.errors.routes_optiques, /XLSX/)

  const duplicate = validateTopologySelection({
    gis: namedFile('network.zip'),
    routes_optiques: namedFile('same.xlsx'),
    plans_de_boite: namedFile('boites.xlsx'),
    plan_de_baie: namedFile('same.xlsx'),
    synoptique: namedFile('synoptique.xlsx'),
  })
  assert.equal(duplicate.valid, false)
  assert.match(duplicate.errors.plan_de_baie, /duplicates/)
})


test('complete role selection is ready to upload', () => {
  const result = validateTopologySelection({
    gis: namedFile('EJA01-MRJ01.zip'),
    routes_optiques: namedFile('Routes_Optiques.xlsx'),
    plans_de_boite: namedFile('Plans_de_Boite.xlsx'),
    plan_de_baie: namedFile('Plan_de_Baie.xlsx'),
    synoptique: namedFile('Synoptique.xlsx'),
  })

  assert.deepEqual(result, { valid: true, errors: {} })
})


test('topology status gives an actionable next step without pretending data is ready', () => {
  assert.deepEqual(topologyStatusPresentation('REGISTERED'), {
    tone: 'pending',
    label: 'Evidence registered',
    action: 'Build topology',
    reason: 'Five evidence sources passed preflight. Build the topology package next.',
  })
  assert.equal(topologyStatusPresentation('BUILDING').action, null)
  assert.equal(topologyStatusPresentation('FAILED').action, 'Rebuild topology')
  assert.equal(topologyStatusPresentation('INVALID').action, 'Rebuild topology')
  assert.equal(topologyStatusPresentation('NOT_CONFIGURED').action, 'Add evidence')
})


test('topology entry is enabled only after a READY status', () => {
  assert.equal(canOpenTopology('READY'), true)
  for (const status of ['REGISTERED', 'BUILDING', 'FAILED', 'INVALID', 'NOT_CONFIGURED', undefined]) {
    assert.equal(canOpenTopology(status), false)
  }
})

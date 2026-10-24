import { expect, test } from '@playwright/test'


const overview = (pm = null) => ({
  project_code: 'EJA01-MRJ01',
  selected_pm: pm,
  pm_nodes: [{ code: 'JAD-MAR-0001' }, { code: 'JAD-MAR-0002' }],
  issue_count: 2,
  edges: [
    { edge_id: 'e1006', cable_code: 'CDI-JAD-MAR-01-1006', origin: 'JAD-MAR-0001', extremity: 'BPE-JAD-MAR-1006', ref_pm: 'JAD-MAR-0001' },
    { edge_id: 'e0013', cable_code: 'CDI-JAD-MAR-01-0013', origin: 'BPE-JAD-MAR-1006', extremity: 'PBO-JAD-MAR-0013', ref_pm: 'JAD-MAR-0001' },
    { edge_id: 'e1017', cable_code: 'CDI-JAD-MAR-02-1017', origin: 'JAD-MAR-0002', extremity: 'BPE-JAD-MAR-1017', ref_pm: 'JAD-MAR-0002' },
  ].filter((edge) => !pm || edge.ref_pm === pm),
})

const service = (used, reserved, unknown, capacity, connectionUnknown = 0) => ({
  cable_code: 'fixture',
  capacity,
  service: { in_service_count: used, reserved_count: reserved, available_confirmed_count: 0, not_applicable_count: 0, unknown_count: unknown, coverage_ratio: (capacity - unknown) / capacity },
  connection: { unconnected_count: 0, passage_count: 0, spliced_count: capacity - connectionUnknown, terminated_count: 0, stored_count: 0, unknown_count: connectionUnknown, coverage_ratio: (capacity - connectionUnknown) / capacity },
  design_eligible: false,
  issue_codes: unknown ? ['FIBRE_STATE_COVERAGE_INCOMPLETE'] : [],
})

const fibres = (code, capacity) => ({
  cable_code: code,
  capacity,
  tubes: [{ tube_no: 1, fibres: Array.from({ length: 12 }, (_, index) => ({ fibre_id: `${code}:T01:F${String(index + 1).padStart(2, '0')}`, global_no: index + 1, fibre_no: index + 1, service_state: index < 10 ? 'IN_SERVICE' : 'RESERVED', connection_state: 'SPLICED', certainty: 'CONFIRMED' })) }],
})

async function mockApi(page) {
  await page.route('**/api/**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname.replace(/^\/api/, '')
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
    if (path === '/health') return json({ status: 'ok' })
    if (path === '/runtime') return json({ status: 'ready' })
    if (path === '/models') return json({ models: [] })
    if (path === '/topology-projects' && request.method() === 'POST') return json({ job_id: 'e2e-topology', topology_status: 'REGISTERED' }, 201)
    if (path === '/jobs/e2e-topology/topology/build' && request.method() === 'POST') return json({ manifest: {}, overview: overview() }, 201)
    if (path === '/jobs/e2e-topology/topology/status') return json({ status: 'READY', job_id: 'e2e-topology' })
    if (path === '/jobs/e2e-topology/topology') return json(overview(url.searchParams.get('pm')))
    if (path === '/jobs/e2e-topology/topology/search') {
      const q = url.searchParams.get('q') || ''
      if (q.includes('0013')) return json([{ object_kind: 'CABLE', object_code: 'CDI-JAD-MAR-01-0013', label: '0013' }])
      if (q.includes('1002')) return json([{ object_kind: 'CABLE', object_code: 'CTR-JAD-MAR-01-1002', label: '1002' }])
      return json([{ object_kind: 'CABLE', object_code: 'CDI-JAD-MAR-01-1006', label: '1006' }])
    }
    if (path.includes('/topology/objects/CTR-JAD-MAR-01-1002')) return json({ object_kind: 'CABLE', object_code: 'CTR-JAD-MAR-01-1002', attributes: { capacity: 24 }, capacity: {}, capacity_ledger: service(0, 0, 24, 24, 24), evidence: [], issues: [] })
    if (path.includes('/topology/objects/CDI-JAD-MAR-01-0013')) return json({ object_kind: 'CABLE', object_code: 'CDI-JAD-MAR-01-0013', attributes: { capacity: 24 }, capacity: {}, capacity_ledger: service(10, 2, 12, 24), evidence: [], issues: [] })
    if (path.includes('/topology/objects/CDI-JAD-MAR-01-1006')) return json({ object_kind: 'CABLE', object_code: 'CDI-JAD-MAR-01-1006', attributes: { capacity: 144 }, capacity: {}, capacity_ledger: service(122, 22, 0, 144), evidence: [], issues: [] })
    if (path.endsWith('/cables/CDI-JAD-MAR-01-0013/fibres')) return json(fibres('CDI-JAD-MAR-01-0013', 24))
    if (path.endsWith('/cables/CDI-JAD-MAR-01-1006/fibres')) return json(fibres('CDI-JAD-MAR-01-1006', 144))
    if (path.endsWith('/cables/CTR-JAD-MAR-01-1002/fibres')) return json(fibres('CTR-JAD-MAR-01-1002', 24))
    if (path.endsWith('/corridor')) return json({ corridor_id: 'shared', members: [{ cable_code: 'CDI-JAD-MAR-01-1006' }, { cable_code: 'CDI-JAD-MAR-01-0013' }] })
    if (path.endsWith('/cables/CDI-JAD-MAR-01-1006/segments')) return json([{ segment_id: 'segment-1', length_m: 3.919, members: [{ cable_code: 'CDI-JAD-MAR-01-1006' }, { cable_code: 'CDI-JAD-MAR-01-1008' }, { cable_code: 'CDI-JAD-MAR-01-1010' }, { cable_code: 'CDI-JAD-MAR-01-1012' }, { cable_code: 'CDI-JAD-MAR-01-1013' }] }])
    if (path.endsWith('/segments')) return json([])
    if (path.includes('/fibres/') && path.endsWith('/trace')) return json({ status: 'COMPLETE', members: [{ member_id: '1', member_kind: 'NODE', object_code: 'JAD-MAR-0001' }, { member_id: '2', member_kind: 'FIBRE', object_code: 'CDI-JAD-MAR-01-1006' }, { member_id: '3', member_kind: 'NODE', object_code: 'PBO-JAD-MAR-0013' }] })
    if (path === '/jobs/e2e-topology/topology/quality') {
      const all = [
        { issue_id: 'i1', severity: 'ERROR', object_kind: 'cable', object_id: 'CDI-JAD-MAR-01-0013', code: 'FIBRE_STATE_COVERAGE_INCOMPLETE', message: '12 fibres unknown' },
        { issue_id: 'i2', severity: 'WARNING', object_kind: 'node', object_id: 'BPE-JAD-MAR-1006', code: 'NB_SPLICES_MISMATCH', message: 'check source' },
      ]
      return json(url.searchParams.get('blocks_design') === 'true' ? all.slice(0, 1) : all)
    }
    return json({ detail: `Unhandled mock route: ${request.method()} ${path}` }, 404)
  })
}

test('PM refresh cannot expose a stale fibre matrix that clears a new selection', async ({ page }) => {
  await mockApi(page)
  await page.goto('/topology/e2e-topology')
  await expect(page.locator('.ft-fibre-cell').first()).toBeVisible()
  let release
  const gate = new Promise(resolve => { release = resolve })
  await page.route('**/api/jobs/e2e-topology/topology?pm=JAD-MAR-0001', async route => {
    await gate
    await route.fulfill({ json: overview('JAD-MAR-0001') })
  })
  await page.getByLabel('Select PM').selectOption('JAD-MAR-0001')
  await expect(page.locator('.ft-fibre-cell')).toHaveCount(0)
  release()
  await page.locator('.ft-fibre-cell').first().click()
  await expect(page.locator('.ft-route-list')).toContainText('PBO-JAD-MAR-0013')
})


test('project intake reaches PM, dual-ledger, issues, segment and fibre route review', async ({ page }) => {
  await mockApi(page)
  await page.goto('/#intake')
  await page.getByLabel('Project code').fill('EJA01-MRJ01')
  const uploads = page.locator('.topology-role input[type=file]')
  await uploads.nth(0).setInputFiles({ name: 'gis.gpkg', mimeType: 'application/geopackage+sqlite3', buffer: Buffer.from('gpkg') })
  for (let index = 1; index < 5; index += 1) await uploads.nth(index).setInputFiles({ name: `evidence-${index}.xlsx`, mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: Buffer.from('xlsx') })
  await page.getByRole('button', { name: 'Register and check evidence' }).click()
  await expect(page.getByText('Evidence registered', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Build topology' }).click()
  await page.getByRole('link', { name: 'Open topology workbench' }).click()
  await expect(page).toHaveURL(/\/topology\/e2e-topology$/)

  await page.getByLabel('Select PM').selectOption('JAD-MAR-0002')
  await expect(page.getByRole('button', { name: /CDI-JAD-MAR-02-1017/ })).toBeVisible()
  await page.getByLabel('Select PM').selectOption('JAD-MAR-0001')
  await page.locator('.ft-search input').fill('1002')
  await page.locator('.ft-search-results button').first().click()
  await expect(page.locator('.ft-capacity')).toContainText('Unknown24')
  await page.locator('.ft-search input').fill('0013')
  await page.locator('.ft-search-results button').first().click()
  await expect(page.locator('.ft-capacity')).toContainText('Unknown12')
  await expect(page.locator('.ft-capacity')).toContainText('Confirmed available0')

  await page.getByRole('button', { name: /^Issues/ }).click()
  await page.getByLabel('Show design blockers only').check()
  await expect(page.locator('.ft-issue-list button')).toHaveCount(1)

  await page.locator('.ft-search input').fill('1006')
  await page.locator('.ft-search-results button').first().click()
  await expect(page.locator('.ft-segment-strip')).toContainText('3.919 m')
  await page.locator('.ft-fibre-cell').first().click()
  await expect(page.locator('.ft-route-list')).toContainText('PBO-JAD-MAR-0013')
})

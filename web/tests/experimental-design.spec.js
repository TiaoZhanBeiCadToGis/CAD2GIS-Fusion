import { test, expect } from '@playwright/test'

const sourceHash = 'A'.repeat(64)
const proposal = (id, from, to, points) => ({
  type: 'Feature',
  geometry: { type: 'LineString', coordinates: points },
  properties: {
    candidate_id: id, premise: from, proposed_endpoint: to,
    route_basis: 'GEOMETRY_ONLY', risk_flags: ['CARRIER_UNVERIFIED'],
  },
})
const proposals = [
  proposal('line-a', 'IMB:I-1', 'BOITE:B-1', [[20, 20], [40, 40]]),
  proposal('line-b', 'IMB:I-2', 'BOITE:B-2', [[25, 22], [45, 42]]),
  proposal('line-c', 'IMB:I-3', 'BOITE:B-3', [[80, 80], [90, 90]]),
]
const collection = (features) => ({ type: 'FeatureCollection', features })

test('map batch selection, visibility, pan, keyboard and one-draft submit', async ({ page }) => {
  let submitted = null
  let savedDrafts = []
  let previewCalls = 0
  let commitAttempts = 0
  await page.route('**/api/**', async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    const send = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
    if (path === '/api/jobs/mock') return send({
      job_id: 'mock', status: 'completed', result: { output_files: [], stats: {}, audit: { counters: {} } },
    })
    if (path === '/api/jobs/mock/design' && request.method() === 'GET') return send({
      stage: 'GAPS_ANALYZED', spatial_status: 'RELATIVE_SPACE', gaps: [], counts: {},
      total_gaps: 0, scenarios: [], scenario_count: 0, versions: [], version_count: 0,
      gap_decision_count: 0, ai_runs: [],
    })
    if (path.endsWith('/design/experimental/scenarios') && request.method() === 'POST') return send({
      generated_experimental_scenario: { scenario_id: 'SCN-EXP-MOCK', metadata: { blocked_premises: [{ premise: 'IMB:I-4', reason: 'MISSING_ENDPOINT' }] } },
    })
    if (path.endsWith('/design/experimental/scenarios/SCN-EXP-MOCK/map')) return send({
      scenario_id: 'SCN-EXP-MOCK', source_gpkg_sha256: sourceHash,
      spatial_status: 'RELATIVE_SPACE', output_crs: null,
      context: collection([{ type: 'Feature', geometry: { type: 'Point', coordinates: [0, 0] }, properties: { layer: 'SITE' } }]),
      proposals: collection(proposals),
    })
    if (path.endsWith('/design/experimental/drafts/preview')) {
      previewCalls += 1
      const ids = request.postDataJSON().selected_candidate_ids
      return send({ scenario_id: 'SCN-EXP-MOCK', selected_candidate_ids: ids, selected_count: ids.length,
        source_gpkg_sha256: sourceHash, revision: commitAttempts ? 1 : 0,
        risk_counts: { CARRIER_UNVERIFIED: ids.length },
        endpoint_basis_counts: { SOURCE_BPE_CODE: ids.length },
        blocked_premises: [{ premise: 'IMB:I-4', reason: 'MISSING_ENDPOINT' }] })
    }
    if (path.endsWith('/design/experimental/drafts') && request.method() === 'GET') return send({ drafts: savedDrafts })
    if (path.endsWith('/design/experimental/drafts/DRAFT-MOCK/map')) return send({
      draft_id: 'DRAFT-MOCK', status: 'EXPERIMENTAL', source_gpkg_sha256: sourceHash,
      spatial_status: 'RELATIVE_SPACE', output_crs: null,
      context: collection([{ type: 'Feature', geometry: { type: 'Point', coordinates: [0, 0] }, properties: { layer: 'SITE' } }]),
      proposals: collection(proposals.filter((item) => submitted.selected_candidate_ids.includes(item.properties.candidate_id))),
    })
    if (path.endsWith('/design/experimental/drafts') && request.method() === 'POST') {
      commitAttempts += 1
      if (commitAttempts === 1) return send({ detail: { code: 'EXPERIMENTAL_REVISION_CONFLICT', message: 'revision changed' } }, 409)
      submitted = request.postDataJSON()
      savedDrafts = [{ draft_id: 'DRAFT-MOCK', path: 'design/experimental/drafts/DRAFT-MOCK', selected_count: submitted.selected_candidate_ids.length }]
      return send({ draft_id: 'DRAFT-MOCK', path: 'design/experimental/drafts/DRAFT-MOCK',
        selected_count: submitted.selected_candidate_ids.length, status: 'EXPERIMENTAL',
        qgz_status: 'UNAVAILABLE', qgz_message: 'not configured', files: { 'proposals.gpkg': {} } })
    }
    return send({ detail: 'not part of this isolated UI fixture' }, 404)
  })

  await page.goto('/result/mock#assisted-design')
  await page.getByRole('button', { name: '生成实验建议线' }).click()
  const map = page.locator('.experimental-map')
  await expect(map.locator('.experimental-map-proposals path')).toHaveCount(3)
  await page.getByRole('button', { name: '框选线路' }).click()
  await map.scrollIntoViewIfNeeded()

  const boxes = await Promise.all([0, 1].map((index) => map.locator('.experimental-map-proposals path').nth(index).boundingBox()))
  const left = Math.min(...boxes.map((box) => box.x)) - 8
  const top = Math.min(...boxes.map((box) => box.y)) - 8
  const right = Math.max(...boxes.map((box) => box.x + box.width)) + 8
  const bottom = Math.max(...boxes.map((box) => box.y + box.height)) + 8
  await page.mouse.move(left, top)
  await page.mouse.down()
  await page.mouse.move(right, bottom, { steps: 8 })
  await page.mouse.up()
  await expect(page.locator('.experimental-stats span').nth(1).locator('b')).toHaveText('2')

  await page.getByRole('button', { name: '隐藏全部建议线' }).click()
  await expect(map.locator('.experimental-map-proposals path')).toHaveCount(0)
  await expect(page.getByRole('button', { name: '框选线路' })).toBeDisabled()
  await map.scrollIntoViewIfNeeded()
  const hiddenBox = await map.boundingBox()
  await page.mouse.move(hiddenBox.x + 80, hiddenBox.y + 80)
  await page.mouse.down()
  await page.mouse.move(hiddenBox.x + 180, hiddenBox.y + 180)
  await page.mouse.up()
  await expect(page.locator('.experimental-stats span').nth(1).locator('b')).toHaveText('2')
  await page.getByRole('button', { name: '显示全部建议线' }).click()
  await expect(map.locator('.experimental-map-proposals path.is-selected')).toHaveCount(2)

  await page.getByRole('button', { name: '平移' }).click()
  await map.scrollIntoViewIfNeeded()
  const beforePan = await map.getAttribute('viewBox')
  const mapBox = await map.boundingBox()
  await page.mouse.move(mapBox.x + mapBox.width / 2, mapBox.y + mapBox.height / 2)
  await page.mouse.down()
  await page.mouse.move(mapBox.x + mapBox.width / 2 + 35, mapBox.y + mapBox.height / 2 + 15)
  await page.mouse.up()
  await expect(map).not.toHaveAttribute('viewBox', beforePan)
  await expect(page.locator('.experimental-stats span').nth(1).locator('b')).toHaveText('2')

  await page.locator('.experimental-keyboard-list summary').click()
  const third = page.getByRole('checkbox', { name: /IMB:I-3.*BOITE:B-3/ })
  await third.focus()
  await page.keyboard.press('Space')
  await expect(page.locator('.experimental-stats span').nth(1).locator('b')).toHaveText('3')
  await page.keyboard.press('Space')
  await expect(page.locator('.experimental-stats span').nth(1).locator('b')).toHaveText('2')

  await page.getByRole('button', { name: '预检所选 2 条并生成草案' }).click()
  const confirmation = page.getByRole('dialog', { name: '确认实验批量草案' })
  await expect(confirmation).toBeVisible()
  await expect(confirmation).toContainText('SOURCE_BPE_CODE')
  await expect(confirmation).toContainText('IMB:I-4')
  await page.getByLabel('复核人').last().fill('TL')
  await page.getByLabel('本次采纳依据').fill('Visual review')
  await page.getByRole('button', { name: '确认并生成独立实验草案' }).click()
  await expect.poll(() => previewCalls).toBe(2)
  await expect(confirmation).toHaveCount(0)
  await expect(page.locator('.experimental-stats span').nth(1).locator('b')).toHaveText('2')
  await page.getByRole('button', { name: '预检所选 2 条并生成草案' }).click()
  await page.getByRole('button', { name: '确认并生成独立实验草案' }).click()
  await expect(page.getByText('DRAFT-MOCK · EXPERIMENTAL / NOT ENGINEERING APPROVED')).toBeVisible()
  expect(submitted.selected_candidate_ids).toEqual(['line-a', 'line-b'])
  await expect(page.locator('.experimental-map-proposals path')).toHaveCount(2)
  await expect(page.getByText('正在预览实验草案 DRAFT-MOCK')).toBeVisible()
  await page.reload()
  await page.getByRole('button', { name: '预览 DRAFT-MOCK' }).click()
  await expect(page.locator('.experimental-map-proposals path')).toHaveCount(2)
})

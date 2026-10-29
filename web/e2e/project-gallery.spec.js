import { expect, test } from '@playwright/test'

const items = [
  {id:'morocco-hca02',title:'HCA02, SRO 94',region:'Morocco',category:'Reference source',status:'Reference',description:'The supplied engineering reference.',crs:'EPSG:4326'},
  {id:'indonesia-review',title:'Hutabohu road review',region:'Indonesia',category:'Review',status:'Review required',description:'Road candidates and source evidence.',crs:'EPSG:32651'},
].map(item=>({...item,preview_url:'/media/morocco-network.png',download_url:`/media/gallery/${item.id}.zip`,available:true,download_available:true}))

test('View filters actual project identities and launches only the chosen project',async({page})=>{
  await page.route('**/api/gallery',route=>route.fulfill({json:{items,desktop:{available:true}}}))
  const launched=[]
  await page.route('**/api/gallery/*/open',route=>{
    expect(route.request().method()).toBe('POST')
    expect(route.request().headers()['x-fiberweave-action']).toBe('open-qgis')
    launched.push(route.request().url().split('/').at(-2))
    return route.fulfill({status:202,json:{status:'launch_requested',message:'QGIS launch requested. Check the QGIS window.'}})
  })
  await page.goto('/')
  await page.getByRole('link',{name:'View',exact:true}).click()
  await expect(page.locator('.gallery-project')).toHaveCount(2)
  await page.getByRole('button',{name:'Morocco',exact:true}).click()
  await expect(page.locator('.gallery-project')).toHaveCount(1)
  await expect(page.locator('.gallery-project h2')).toHaveText('HCA02, SRO 94')
  await expect(page.getByRole('link',{name:'Download project'})).toHaveAttribute('href','/media/gallery/morocco-hca02.zip')
  await page.getByRole('button',{name:'Open in QGIS'}).click()
  await expect(page.locator('.gallery-notice')).toContainText('launch requested')
  expect(launched).toEqual(['morocco-hca02'])
  await page.getByRole('button',{name:'All projects'}).click()
  await page.getByRole('searchbox',{name:'Search QGIS projects'}).fill('Hutabohu')
  await expect(page.locator('.gallery-project h2')).toHaveText('Hutabohu road review')
  await page.setViewportSize({width:320,height:900})
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
})

test('static View keeps real download links but disables desktop launch without the service',async({page})=>{
  await page.route('**/api/gallery',route=>route.fulfill({status:503,json:{detail:'Unavailable'}}))
  await page.route('**/media/gallery/catalog.json',route=>route.fulfill({json:{items}}))
  await page.goto('/#view')
  await expect(page.getByRole('button',{name:'Open in QGIS'}).first()).toBeDisabled()
  await expect(page.locator('.gallery-access-note')).toContainText('Preview mode')
  await expect(page.getByRole('link',{name:'Download project'})).toHaveCount(2)
})

test('native plugin link opens the same website API settings dialog',async({page})=>{
  await page.route('**/api/agent/status',route=>route.fulfill({json:{ready:false}}))
  await page.goto('/?settings=agent')
  await expect(page.getByRole('dialog',{name:'Agent connection'})).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).not.toBeVisible()
  await expect(page.locator('.hero-film')).toHaveCount(0)
})

test('View refreshes the published revision and exposes source review', async ({page}) => {
  let revision = 'one'
  await page.route('**/api/gallery', route => route.fulfill({json: {
    items: [{...items[0], title: `Current ${revision}`, phase: revision,
      review_url: '/api/delivery-review/corpus/ID-Test/ui'}], desktop: {available: true},
  }}))
  await page.goto('/#view')
  await expect(page.locator('.gallery-project h2')).toHaveText('Current one')
  await expect(page.getByRole('link', {name: 'Review source & map'})).toHaveAttribute('href', '/api/delivery-review/corpus/ID-Test/ui')
  revision = 'two'
  await page.getByRole('button', {name: 'Refresh', exact: true}).click()
  await expect(page.locator('.gallery-project h2')).toHaveText('Current two')
})

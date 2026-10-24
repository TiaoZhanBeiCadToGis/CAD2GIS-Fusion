import { expect, test } from '@playwright/test'

test('API connection is tested, shared with Agent calls, and never stores the key in the browser', async ({ page }) => {
  let active = false
  await page.route('**/api/health', route => route.fulfill({ json: { agent_connection_contract: 1 } }))
  await page.route('**/api/agent/status', route => route.fulfill({ json: { ready: true, model: active ? 'session-model' : 'server-model', service: 'https://example.test/v1' } }))
  await page.route('**/api/models/api/list', route => route.fulfill({ json: { models: ['session-model'] } }))
  await page.route('**/api/models/api/test', route => route.fulfill({ json: { model: 'session-model', wall_seconds: 0.5 } }))
  await page.route('**/api/agent/connections', async route => {
    expect(route.request().postDataJSON()).toEqual({base_url:'https://example.test/v1',api_key:'test-only-secret',model:'session-model'})
    active = true
    await route.fulfill({json:{connection_ref:'opaque-session-reference',model:'session-model'}})
  })
  await page.route('**/api/agent/test', async route => {
    expect(route.request().headers()['x-agent-connection']).toBe('opaque-session-reference')
    await route.fulfill({json:{model:'session-model',wall_seconds:0.5}})
  })
  await page.goto('/')
  await page.getByRole('button',{name:'Agent settings'}).click()
  const dialog=page.getByRole('dialog')
  await dialog.getByLabel('Base URL',{exact:true}).fill('https://example.test/v1')
  await dialog.getByLabel('API key',{exact:true}).fill('test-only-secret')
  await dialog.getByRole('button',{name:'Load models'}).click()
  await expect(dialog.getByRole('status')).toContainText('1 models')
  await dialog.getByLabel('Model',{exact:true}).fill('session-model')
  await dialog.getByRole('button',{name:'Test & use connection'}).click()
  await expect(dialog.getByRole('status')).toContainText('Connected.')
  await expect(dialog.getByLabel('API key',{exact:true})).toHaveValue('')
  expect(await page.evaluate(()=>JSON.stringify({...localStorage,...sessionStorage}))).not.toContain('test-only-secret')
  await dialog.getByRole('button',{name:'Test active connection'}).click()
  await expect(dialog.getByRole('status')).toContainText('Test passed.')
  await dialog.getByRole('button',{name:'Deployment guide'}).click()
  await expect(dialog).toContainText('FIBERWEAVE_AGENT_BASE_URL')
  await page.keyboard.press('Escape')
  await expect(dialog).not.toBeVisible()
})

test('typewriter retracts the current phrase before the next one', async ({ page }) => {
  await page.emulateMedia({ reducedMotion:'no-preference' })
  await page.setViewportSize({width:320,height:900})
  await page.goto('/')
  const frames = await page.evaluate(async()=>{
    const values=[]
    const node=document.querySelector('.code-line code')
    const observer=new MutationObserver(()=>values.push({text:node.textContent,width:document.querySelector('.code-line').getBoundingClientRect().width,empty:document.querySelector('.code-line').textContent,overflow:document.querySelector('.code-line').getBoundingClientRect().right>innerWidth}))
    observer.observe(node,{childList:true,subtree:true,characterData:true})
    await new Promise(resolve=>setTimeout(resolve,12500));observer.disconnect();return values
  })
  expect(frames.some(frame=>frame.overflow)).toBe(false)
  const cursor=await page.locator('.typewriter-cursor').evaluate(el=>({text:el.textContent,border:getComputedStyle(el).borderLeftWidth}))
  expect(cursor.text).toBe('')
  expect(parseFloat(cursor.border)).toBeGreaterThan(0)
  expect(frames.find(frame=>frame.text==='').empty).toBe('</>')
  expect(frames.find(frame=>frame.text==='').width).toBeLessThan(frames.find(frame=>frame.text==='REVIEW THE NETWORK').width)
  const words=frames.map(frame=>frame.text)
  expect(words).toContain('DESIGN WITH EVIDENCE')
  expect(words).toContain('READ THE DRAWIN')
  expect(words).toContain('')
  expect(words.slice(words.indexOf('') + 1)[0]).toBe('R')
  const retract = words.slice(0, words.indexOf('') + 1)
  expect(retract.every((text, i) => i === 0 || text.length <= retract[i - 1].length)).toBe(true)
  expect(words).toContain('REVIEW THE NETWORK')
})


test('stale backend reports restart before sending credentials to a model service', async ({page})=>{
  await page.route('**/api/health', route=>route.fulfill({json:{service:'cad2gis'}}))
  await page.route('**/api/agent/status', route=>route.fulfill({json:{ready:false}}))
  let calls=0
  await page.route('**/api/models/api/**', route=>{calls++;return route.fulfill({json:{}})})
  await page.goto('/')
  await page.getByRole('button',{name:'Agent settings'}).click()
  const dialog=page.getByRole('dialog')
  await dialog.getByLabel('Base URL',{exact:true}).fill('https://example.test/v1')
  await dialog.getByLabel('API key',{exact:true}).fill('not-to-be-sent')
  await dialog.getByLabel('Model',{exact:true}).fill('session-model')
  await dialog.getByRole('button',{name:'Test & use connection'}).click()
  await expect(dialog.getByRole('alert')).toContainText('Start-FiberWeave.cmd')
  expect(calls).toBe(0)
})

'use strict'

// Optional browser check. Use the same playwright-core installation as ui/checks/browser.cjs.
const assert = require('node:assert/strict')
const {spawn} = require('node:child_process')
const {once} = require('node:events')
const {join} = require('node:path')
const {chromium} = require('playwright-core')

function address(child) {
  return new Promise((resolve, reject) => {
    let output = ''
    const timeout = setTimeout(() => reject(Error('No local schedule URL. ' + output)), 20000)
    child.on('error', reject)
    child.on('exit', code => {
      clearTimeout(timeout)
      reject(Error('Room demo exited with code ' + code))
    })
    child.stdout.on('data', chunk => {
      output += chunk
      const match = output.match(/^Open (http:\/\/127\.0\.0\.1:\d+)\/$/m)
      if (match) {
        clearTimeout(timeout)
        resolve(match[1])
      }
    })
  })
}

async function verify(browser, origin, width) {
  const page = await browser.newPage({viewport: {width, height: 900}, serviceWorkers: 'block'})
  page.setDefaultTimeout(15000)
  const errors = []
  const ids = new Set()
  let busy = false, publications = 0, observations = 0
  page.on('pageerror', error => errors.push(error.message))
  await page.route('**/*', route => {
    const url = new URL(route.request().url())
    if (url.origin !== origin) {
      errors.push(url.origin)
      return route.abort()
    }
    if (url.pathname === '/api/publish') publications++
    if (url.pathname === '/api/observe') observations++
    if (url.pathname === '/api/results' && busy) {
      busy = false
      return route.fulfill({json: {busy: true}})
    }
    return route.continue()
  })
  await page.goto(origin)
  for (const fixed of [false, true]) {
    busy = true // Exercise a competing lookup without replaying the change.
    await page.click(fixed ? '#repair' : '#reproduce')
    await page.waitForFunction(() => ['stage', 'lobby'].every(
      screen => document.getElementById(screen + '-room').textContent === 'Studio B'))
    assert.equal(await page.locator('button:disabled').count(), 2)
    await page.waitForSelector('#reproduce:enabled')
    assert.equal(await page.textContent('#stage-room'), 'Studio B')
    assert.equal(await page.textContent('#lobby-room'), fixed ? 'Studio B' : 'Studio A')
    assert.equal(await page.textContent('#delivery'), 'Completed')
    assert.equal(await page.textContent('#display'), fixed ? 'Completed' : 'Missing lobby-current')
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
    const event = await page.textContent('#event')
    assert.match(event, /^[\da-f-]{36}$/)
    ids.add(event)
    const dashboard = new URL(await page.getAttribute('#dashboard', 'href'))
    assert.match(dashboard.origin, /^http:\/\/127\.0\.0\.1:\d+$/)
    const reply = await page.request.get(dashboard.origin + '/api/lookup', {
      headers: {'X-Nomarch-Event': event}, maxRedirects: 0,
    })
    assert.equal(reply.status(), 200)
    const {rows, limited} = await reply.json()
    assert.equal(limited, false)
    const observed = rows.map(r => [r.pipeline, r.id, r.completed, Number(r.mask), r.missing || []])
    observed.sort((a, b) => a[0].localeCompare(b[0]))
    assert.deepEqual(observed, [
      ['room-delivery', event, true, 7, []],
      ['room-display', event, fixed, fixed ? 7 : 3, fixed ? [] : ['lobby-current']],
    ])
  }
  assert.equal(ids.size, 2)
  assert.equal(publications, 2)
  assert.equal(observations, 8)
  assert.deepEqual(errors, [])
  await page.close()
  console.log(width + 'px · both room changes matched the dashboard')
}

async function main() {
  const child = spawn('python3', ['-B', join(__dirname, 'run.py')], {stdio: ['ignore', 'pipe', 'inherit']})
  const stop = () => child.kill('SIGTERM')
  process.once('SIGINT', stop)
  process.once('SIGTERM', stop)
  let browser
  try {
    const origin = await address(child)
    browser = await chromium.launch({headless: true})
    for (const width of [1440, 375]) await verify(browser, origin, width)
  } finally {
    if (child.pid && child.exitCode === null && child.signalCode === null) {
      const done = once(child, 'exit')
      stop()
      await done
    }
    await browser?.close()
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })

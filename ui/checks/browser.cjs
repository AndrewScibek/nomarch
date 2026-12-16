'use strict'

const assert = require('node:assert/strict')
const {execFileSync, spawn} = require('node:child_process')
const {once} = require('node:events')
const {mkdtempSync, rmSync, writeFileSync} = require('node:fs')
const {createServer} = require('node:http')
const {tmpdir} = require('node:os')
const {join, resolve} = require('node:path')
const {chromium} = require('playwright-core')

const paths = new Set(['/', '/app.js', '/chart.js', '/examples.js', '/examples.css', '/lookup.js', '/map.js', '/reports.js', '/timings.js', '/styles.css', '/favicon.svg', '/api/state', '/api/reports', '/api/lookup'])

function listening(child) {
  return new Promise((ok, fail) => {
    let log = ''
    const timeout = setTimeout(() => fail(Error('Dashboard did not start: ' + log)), 8000)
    child.stderr.on('data', chunk => {
      log += chunk
      const url = log.match(/Nomarch UI listening on (http:\/\/127\.0\.0\.1:\d+)/)?.[1]
      if (url) { clearTimeout(timeout); ok(url) }
    })
    child.once('error', error => { clearTimeout(timeout); fail(error) })
    child.once('close', code => { clearTimeout(timeout); fail(Error('Dashboard exited: ' + code + '\n' + log)) })
  })
}

async function stop(child) {
  if (!child?.pid || child.exitCode !== null || child.signalCode !== null) return
  const exited = once(child, 'exit')
  const force = setTimeout(() => child.kill('SIGKILL'), 6000)
  child.kill('SIGTERM')
  try { await exited } finally { clearTimeout(force) }
}

async function openPage(browser, origin, problems, viewport, {state, reportFixture, touch = false} = {}) {
  const context = await browser.newContext({
    viewport, hasTouch: touch, isMobile: touch, serviceWorkers: 'block', colorScheme: 'light', locale: 'en-US', timezoneId: 'UTC',
  })
  const hits = []
  await context.route('**/*', route => {
    const request = route.request(), url = new URL(request.url())
    if (url.origin !== origin || request.method() !== 'GET' || !paths.has(url.pathname)) {
      problems.push(request.method() + ' ' + url)
      return route.abort()
    }
    hits.push(url.pathname)
    if (state && url.pathname === '/api/state') return route.fulfill({json: state})
    if (reportFixture && url.pathname === '/api/reports') return route.fulfill({json: reportFixture})
    return route.continue()
  })
  await context.routeWebSocket('**/*', socket => {
    problems.push('WebSocket ' + socket.url())
    socket.close()
  })
  const page = await context.newPage()
  page.setDefaultTimeout(6000)
  page.on('pageerror', error => problems.push(error.message))
  page.on('console', message => { if (message.type() === 'error') problems.push(message.text()) })
  page.on('response', response => { if (response.status() >= 400) problems.push(response.status() + ' ' + response.url()) })
  return {page, hits}
}

function isState(request, range, pipeline = '') {
  const url = new URL(request.url())
  return url.pathname === '/api/state' && url.searchParams.get('range') === range &&
    url.searchParams.get('pipeline') === pipeline
}

async function loadState(page, range, pipeline, action) {
  const [response] = await Promise.all([page.waitForResponse(r => isState(r, range, pipeline)), action()])
  assert.equal(response.status(), 200)
  return response.json()
}

async function noOverflow(page, view) {
  const width = await page.evaluate(() => ({visible: document.documentElement.clientWidth,
    scroll: document.documentElement.scrollWidth}))
  assert.equal(width.scroll, width.visible, view + ' has horizontal page overflow')
}

async function inspectFromSearch(page, view) {
  const searchHeading = page.getByRole('heading', {name: 'Incomplete events'})
  await page.getByRole('link', {name: 'Loss reports'}).click()
  await searchHeading.waitFor()
  const search = page.getByRole('searchbox')
  const reports = page.locator('.report-table tbody tr')
  await reports.first().waitFor()
  await noOverflow(page, view + ' reports')
  const id = await reports.first().locator('code').textContent()
  const pipeline = await reports.first().getByRole('cell').nth(1).innerText()
  assert.match(id, /^[0-9a-f-]{36}$/)
  await search.fill(id)
  assert.equal(await reports.count(), 1)
  await reports.getByRole('button', {name: id}).click()
  const dialog = page.getByRole('dialog', {name: 'Loss report'})
  await dialog.waitFor()
  assert.equal(await dialog.getByRole('link', {name: 'Open in Grafana'}).count(), 0)
  assert.equal(await dialog.locator('#eventID').innerText(), id)
  assert.match(await dialog.locator('.mask').innerText(), /^0b[01]{32}$/)
  await dialog.getByRole('heading', {name: 'Missing required services'}).waitFor()
  assert(!page.url().includes(id), 'Report UUID entered the address')
  await noOverflow(page, view + ' dialog')
  const missing = await dialog.locator('.chips .pill').allTextContents()
  await dialog.getByRole('button', {name: 'Service map'}).click()
  const map = page.getByRole('dialog', {name: 'Service map'})
  await map.waitFor()
  assert.equal(await map.locator('code').innerText(), id)
  assert.deepEqual((await map.locator('.map-node:has(.orange) strong').allTextContents()).sort(), missing.sort())
  assert(!page.url().includes(id), 'Map UUID entered the address')
  await noOverflow(page, view + ' report map')
  await page.keyboard.press('Escape')
  await map.waitFor({state: 'hidden'})
  assert.equal(await page.evaluate(() => document.activeElement.id), 'map-report')
  await page.keyboard.press('Escape')
  await dialog.waitFor({state: 'hidden'})
  await search.fill('no-synthetic-matches-here')
  await page.getByText('No matching reports', {exact: true}).waitFor()
  await search.fill('')
  return pipeline
}

const catalog = 'catalog-change'
const release = 'release-candidate'

function serviceLossFixture(demo) {
  return [
    [catalog, ['published', 'cache-invalidated']],
    [catalog, ['published']],
    [release, ['published']],
    [catalog, ['published-late']],
  ].map(([pipeline, missing], i) => {
    const {services} = demo.pipelines.find(row => row.name === pipeline).definition
    const mask = services.reduce((bits, service, bit) => bits | (missing.includes(service.name) ? 0 : 1 << bit), 0)
    return {pipeline, missing, mask: '0b' + mask.toString(2).padStart(32, '0'),
      id: '00000000-0000-4000-8000-00000000000' + (i + 1), at: demo.at - i * 1000}
  })
}

async function checkServiceLossReports(page, fixture) {
  await page.getByRole('heading', {name: 'Most missed services'}).waitFor()
  const catalogRank = page.getByRole('button', {name: 'published in ' + catalog + ', 2 reports', exact: true})
  const releaseRank = page.getByRole('button', {name: 'published in ' + release + ', 1 report', exact: true})
  await page.getByRole('button', {name: 'cache-invalidated in ' + catalog + ', 1 report', exact: true}).waitFor()
  await page.getByRole('button', {name: 'published-late in ' + catalog + ', 1 report', exact: true}).waitFor()

  const rows = page.locator('.report-table tbody code')
  const expectReports = async (...indices) => {
    await rows.first().waitFor()
    assert.deepEqual(await rows.allTextContents(), indices.map(i => fixture[i].id))
  }
  await expectReports(0, 1, 2, 3)
  await catalogRank.tap()
  assert.equal(await catalogRank.getAttribute('aria-pressed'), 'true')
  await expectReports(0, 1)

  const search = page.getByRole('searchbox')
  await search.fill('CACHE-INVALIDATED')
  await expectReports(0)
  assert.equal(await catalogRank.getAttribute('aria-pressed'), 'true')
  await search.fill(fixture[2].id)
  await page.getByText('No matching reports', {exact: true}).waitFor()
  await page.getByRole('button', {name: 'Clear filter'}).tap()
  assert.equal(await catalogRank.getAttribute('aria-pressed'), 'false')
  await expectReports(2)
  await search.fill('')
  await releaseRank.tap()
  await expectReports(2)
  await releaseRank.tap()
  await expectReports(0, 1, 2, 3)
  await noOverflow(page, 'mobile service ranking')
  await catalogRank.tap()
  await page.getByRole('button', {name: 'Combinations', exact: true}).tap()
  await expectReports(0, 1, 2, 3)
  await page.getByRole('button', {name: 'Exactly published in ' + catalog + ', 1 report'}).tap()
  await expectReports(1)
  await page.getByRole('button', {name: 'Exactly published and cache-invalidated in ' + catalog + ', 1 report'}).tap()
  await expectReports(0)
  await search.fill('CACHE')
  await page.getByRole('button', {name: 'Services', exact: true}).tap()
  assert.equal(await search.inputValue(), 'CACHE')
  await expectReports(0)
  await search.fill('')
  await rows.nth(3).tap()
  await page.getByText(/The loaded configuration differs/).waitFor()
  assert.equal(await page.locator('#map-report').count(), 0)
  await page.locator('#close').tap()

  await page.getByRole('link', {name: 'Pipelines', exact: true}).tap()
  await page.getByRole('button', {name: catalog, exact: true}).tap()
  await checkSizing(page)
  await page.locator('#map-pipeline').tap()
  const map = page.locator('#service-map')
  const focus = map.getByLabel('Map focus')
  assert.equal(await focus.inputValue(), 'all')
  assert.equal(await map.locator('.map-node .pill').count(), 0)
  assert.equal(await map.locator('.map-node').count(), 4)
  await map.getByRole('button', {name: /search-visible/}).tap()
  assert.deepEqual(await map.locator('.map-node strong').allTextContents(), ['published', 'search-visible'])
  await focus.selectOption('all')
  assert.equal(await map.locator('.map-node').count(), 4)
  await map.getByRole('button', {name: 'Close service map'}).tap()
  const service = page.locator('.services li').filter({has: page.getByText('published', {exact: true})})
  await service.getByRole('button', {name: '2 loss reports', exact: true}).tap()
  await page.getByRole('heading', {name: 'Incomplete events'}).waitFor()
  assert.equal(await page.getByRole('combobox', {name: 'Filter by pipeline'}).inputValue(), catalog)
  assert.equal(await catalogRank.getAttribute('aria-pressed'), 'true')
  await expectReports(0, 1)
  await noOverflow(page, 'mobile service reports')
}

async function checkReportVersions(browser, origin, problems, demo) {
  const {page} = await openPage(browser, origin, problems, {width: 1440, height: 1000})
  const data = structuredClone(demo)
  data.interval = 60000
  const fixture = serviceLossFixture(data)
  fixture[3].at = data.at - data.range + 1
  data.log.count = fixture.length
  let states = 'session-1', list = 'session-1', loads = 0, payload = fixture, after
  const headers = id => id ? {'Nomarch-Report-Version': id} : {}
  await page.route(origin + '/api/state?*', route => route.fulfill({json: data, headers: headers(states)}))
  await page.route(origin + '/api/reports', route => {
    loads++
    after = route.request().headers()['nomarch-report-after']
    // A broken response must never earn a reusable version.
    if (list === 'broken') return route.fulfill({body: '[', headers: headers(states)})
    return route.fulfill({json: payload, headers: headers(list)})
  })
  await page.goto(origin + '/#reports')
  const rows = page.locator('.report-table tbody code')
  const expect = async (requests, ids) => {
    assert.equal(loads, requests)
    assert.deepEqual(await rows.allTextContents(), ids.map(i => fixture[i].id))
  }
  const refresh = async () => {
    const old = await page.locator('.report-panel').elementHandle()
    await loadState(page, '15m', '', () => page.locator('#refresh').click())
    await old.waitForElementState('hidden')
  }
  await rows.first().waitFor()
  await expect(1, [0, 1, 2, 3])
  assert.equal(after, undefined)
  data.at += 2
  await refresh()
  await expect(1, [0, 1, 2])
  // Another collection finishes between the state and list requests.
  states = 'session-2'
  list = 'session-3'
  const latest = {...fixture[0], id: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'}
  payload = {rows: [latest], keep: 3}
  fixture.unshift(latest)
  fixture.pop()
  await refresh()
  assert.equal(after, 'session-1')
  await expect(2, [0, 1, 2, 3])
  states = list
  await refresh()
  await expect(2, [0, 1, 2, 3])
  states = 'next-session-3'
  list = 'broken'
  await refresh()
  await page.getByText('Reports unavailable', {exact: true}).waitFor()
  await expect(3, [])
  list = states
  payload = fixture
  await refresh()
  await expect(4, [0, 1, 2, 3])
  assert.equal(after, undefined)
  states = list = 'next-session-4'
  payload = {rows: [latest], keep: 5}
  await refresh()
  await expect(5, [])
  payload = fixture
  await refresh()
  await expect(6, [0, 1, 2, 3])
  assert.equal(after, undefined)
  states = list = null
  await refresh()
  await refresh()
  await expect(8, [0, 1, 2, 3])
  assert.equal(after, undefined)

  // A repeated UUID and timestamp can describe different missing workers.
  // Keep Enter on the report the operator focused as new rows arrive.
  const original = {...latest, missing: ['original worker']}
  const newer = {...original, missing: ['later worker']}
  const button = page.locator('.report-table tbody button')
  for (const partial of [true, false]) {
    states = list = 'restart-' + partial
    payload = [original]
    await refresh()
    await button.first().focus()
    states = list = 'duplicate-' + partial
    payload = partial ? {rows: [newer], keep: 1} : [newer, original]
    const old = await page.locator('.report-panel').elementHandle()
    await page.evaluate(() => document.getElementById('refresh').click())
    await old.waitForElementState('hidden')
    assert.equal(await button.count(), 2)
    assert.ok(await button.last().evaluate(el => el === document.activeElement))
    await page.keyboard.press('Enter')
    await page.locator('#detail').getByText('original worker', {exact: true}).waitFor()
    await page.keyboard.press('Escape')
    const malformed = {...original, missing: undefined}
    states = list = 'invalid-' + partial
    payload = partial ? {rows: [malformed], keep: 1} : [malformed]
    await refresh()
    assert.equal(await button.count(), 0)
    await page.getByText('Reports unavailable', {exact: true}).waitFor()
    payload = [original]
    await refresh()
    assert.equal(after, undefined)
    assert.equal(await button.count(), 1)
  }
  await page.context().close()
}

async function checkCombinations(browser, origin, problems, demo) {
  const names = [['a', 'b'], ['b', 'a'], ['a + b'], ['a'], ['b'], ['cache'], ['cache '], ['a', 'b']]
  const fixture = names.map((missing, i) => ({
    pipeline: i === 7 ? release : catalog, missing, mask: '0b' + '0'.repeat(32), at: demo.at - i * 1000,
    id: '00000000-0000-4000-8000-00000000000' + (i + 1),
  }))
  const {page} = await openPage(browser, origin, problems, {width: 320, height: 700},
    {state: demo, reportFixture: fixture})
  await page.goto(origin + '/#reports')
  await page.getByRole('button', {name: 'Combinations', exact: true}).click()
  const ranks = page.locator('.rank')
  const expand = page.getByRole('button', {name: 'Show 3 more', exact: true})
  assert.equal(await ranks.count(), 4)
  await expand.press('Enter')
  assert.equal(await ranks.count(), 7)
  await page.getByRole('button', {name: 'Exactly "cache\\u0020" in ' + catalog + ', 1 report'}).waitFor()
  await page.getByRole('button', {name: 'Exactly cache in ' + catalog + ', 1 report'}).waitFor()
  assert.equal(await ranks.nth(4).evaluate(node => document.activeElement === node), true)
  assert.equal((await ranks.locator('strong').allTextContents()).reduce((n, s) => n + Number(s), 0), fixture.length)
  await noOverflow(page, 'mobile combinations')
  const pair = page.getByRole('button', {name: 'Exactly a and b in ' + catalog + ', 2 reports'})
  const rows = page.locator('.report-table tbody code')
  await pair.click()
  assert.deepEqual(await rows.allTextContents(), [fixture[0].id, fixture[1].id])
  fixture[0].missing.reverse()
  await Promise.all([page.waitForResponse(r => r.url().endsWith('/api/reports')), page.locator('#refresh').click()])
  await page.locator('.report-table tbody tr:first-child').getByText('b, a', {exact: true}).waitFor()
  assert.equal(await pair.getAttribute('aria-pressed'), 'true')
  assert.equal(await page.locator('.applied-filter strong').first().innerText(), 'a + b')
  await page.getByRole('button', {name: 'Exactly "a + b" in ' + catalog + ', 1 report'}).click()
  assert.deepEqual(await rows.allTextContents(), [fixture[2].id])
  await page.getByRole('button', {name: 'Exactly a and b in ' + release + ', 1 report'}).click()
  assert.deepEqual(await rows.allTextContents(), [fixture[7].id])
  await page.getByRole('button', {name: 'Top 4', exact: true}).click()
  assert.equal(await ranks.count(), 4)
  assert.deepEqual(await rows.allTextContents(), [fixture[7].id])
  await page.locator('#clear-service').click()
  assert.equal(await rows.count(), 8)
  await page.context().close()
}

async function checkMapEdges(browser, origin, problems, demo) {
  const state = structuredClone(demo)
  state.selected = catalog
  const {definition} = state.pipelines.find(p => p.name === catalog)
  const services = Array.from({length: 32}, (_, i) => ({
    name: 'worker ' + i, required: true, children: [],
  }))
  const long = '<input>' + 'a'.repeat(90)
  services[31].name = long
  services[0].children = ['worker 1', 'worker 1', long]
  services[1].children = ['worker 0', 'worker 1']
  services[2].children = [long]
  definition.services = services
  const {page} = await openPage(browser, origin, problems, {width: 320, height: 700}, {state})
  await page.goto(origin + '/#pipelines?pipeline=' + catalog)
  await page.locator('#map-pipeline').click()
  const map = page.locator('#service-map')
  const focus = map.getByLabel('Map focus')
  assert.equal(await focus.locator('option').count(), 32)
  assert.equal(await map.locator('input').count(), 0)
  assert.equal(await map.locator('.map-group').last().locator('.map-node').count(), 2)
  await focus.selectOption('31')
  assert.deepEqual(await map.locator('.map-node strong').allTextContents(), ['worker 0', 'worker 2', long])
  assert(await map.evaluate(e => e.scrollWidth <= e.clientWidth))
  await focus.selectOption('1')
  await map.getByText('Links to itself').waitFor()
  assert.equal(await map.locator('.focused').count(), 1)
  await focus.selectOption('3')
  assert.equal(await map.locator('.map-edge').count(), 0)
  await page.context().close()
}

async function checkSizing(page) {
  const rate = page.getByLabel('New IDs / second')
  const seconds = page.getByLabel('Window (seconds)')
  const result = page.locator('#estimate')
  const meter = page.locator('.capacity-bar')
  await meter.waitFor()
  const limit = Number(await meter.getAttribute('max'))
  assert(limit > 0)
  await seconds.fill('100')
  await rate.fill('0.14')
  assert.match(await result.innerText(), /^14 slots /)
  await seconds.fill('1')
  await rate.fill(String(limit))
  assert.match(await result.innerText(), /at the configured limit/)
  await rate.fill(String(limit + 7))
  assert.match(await result.innerText(), /7 above the limit/)
  await noOverflow(page, 'mobile sizing')
  const current = await rate.elementHandle()
  await page.evaluate(() => document.getElementById('refresh').click())
  await page.waitForFunction(input => !input.isConnected, current)
  assert.equal(await rate.inputValue(), String(limit + 7))
  assert.equal(await seconds.inputValue(), '1')
  await seconds.fill('0')
  assert.match(await result.innerText(), /positive whole number/)
  await page.getByRole('button', {name: 'Reset', exact: true}).tap()
  assert.equal(await seconds.inputValue(), '90')
  assert.equal(Number(await meter.getAttribute('max')), limit)
}

function quietState(demo) {
  const idle = data => Object.fromEntries(Object.entries(data).map(([key, value]) => [
    key, typeof value === 'number' && key !== 'seconds' ? 0 : value,
  ]))
  return {...demo, demo: false, log: {enabled: false, partial: false, count: 0}, gaps: 0,
    intake: undefined, batchBars: undefined, barPeriod: undefined,
    summary: {...idle(demo.summary), p95: null, above: false}, lifetime: {...idle(demo.lifetime), added: 137},
    pipelines: demo.pipelines.map(row => ({...idle(row), p95: null, above: false})),
    points: demo.points.map(({at}) => ({at, rate: 0, completeRate: 0, incomplete: 0, rejected: 0})),
  }
}

async function checkProcessHistory(browser, origin, problems, demo) {
  const state = quietState(demo)
  const edge = Math.floor(state.at / 10000) * 10000
  Object.assign(state, {at: edge + 125, range: 300000, barPeriod: 10000, points: [],
    processBars: [
      {through: edge - 10000, samples: 2, cpuIntervals: 2, cpuSeconds: 4, seconds: 10, rssSamples: 1, rss: 20971520},
      {through: edge, samples: 1, cpuIntervals: 0, cpuSeconds: 0, seconds: 0, rssSamples: 1, rss: 0, gap: true},
      {through: edge + 125, samples: 1, cpuIntervals: 1, cpuSeconds: 0, seconds: .125, rssSamples: 0, rss: 0},
    ]})
  const {page, hits} = await openPage(browser, origin, problems, {width: 1392, height: 1024}, {state, touch: true})
  try {
    const request = page.waitForRequest(r => isState(r, '5m'))
    await page.goto(origin + '/#connection?range=5m')
    assert.equal(new URL((await request).url()).searchParams.get('view'), 'process')
    const cpu = page.getByRole('slider', {name: /average CPU usage/})
    const memory = page.getByRole('slider', {name: /resident memory/})
    await cpu.waitFor()
    await page.getByRole('button', {name: 'Pause automatic updates'}).click()
    await noOverflow(page, 'desktop process history')
    assert.equal(await page.locator('#plot-cpu .zero').count(), 1)
    assert.equal(await page.locator('#plot-memory .zero').count(), 1)
    assert.equal(await page.locator('#plot-cpu .partial').count(), 1)
    assert.equal(await page.locator('#plot-memory .partial').count(), 3)
    await cpu.press('Home')
    assert.match(await cpu.getAttribute('aria-valuetext'), /400 mCPU average\n2 intervals · 10 s observed$/)
    await cpu.press('ArrowRight')
    assert.match(await cpu.getAttribute('aria-valuetext'), /No CPU interval/)
    await cpu.press('End')
    assert.match(await cpu.getAttribute('aria-valuetext'), /0 mCPU average\n1 interval · 0.125 s observed/)
    await memory.press('Home')
    assert.match(await memory.getAttribute('aria-valuetext'), /20 MiB highest sample\n1 sample · Partial data/)
    await memory.press('ArrowRight')
    assert.match(await memory.getAttribute('aria-valuetext'), /0 MiB highest sample/)
    const active = () => page.evaluate(() => document.activeElement.parentElement.id)
    await page.setViewportSize({width: 320, height: 640})
    await page.waitForFunction(() => Array.from(document.querySelectorAll('.plot svg')).every(svg => +svg.getAttribute('width') < 320))
    assert.equal(await active(), 'plot-memory')
    assert.equal(await memory.getAttribute('aria-valuenow'), '2')
    await noOverflow(page, 'mobile process history')
    const old = await memory.elementHandle()
    await page.evaluate(() => document.getElementById('refresh').click())
    await page.waitForFunction(node => !node.isConnected, old)
    assert.equal(await active(), 'plot-memory')
    assert.equal(await memory.getAttribute('aria-valuenow'), '2')
    await memory.press('End')
    assert.match(await memory.getAttribute('aria-valuetext'), /No memory sample/)
    await memory.press('Escape')
    await page.locator('#plot-memory .tooltip').waitFor({state: 'hidden'})
    const bar = page.locator('#plot-cpu rect.bar')
    await bar.tap({force: true})
    await page.locator('#plot-cpu .tooltip').waitFor()
    assert.match(await cpu.getAttribute('aria-valuetext'), /400 mCPU/)
    for (const row of state.processBars) Object.assign(row, {cpuIntervals: 0, cpuSeconds: 0, seconds: 0, rssSamples: 0, rss: 0})
    await page.locator('#refresh').tap()
    await page.getByText('No CPU interval', {exact: true}).waitFor()
    await page.getByText('No memory sample', {exact: true}).waitFor()
    assert.equal(await page.getByRole('slider').count(), 0)
    assert.equal(hits.includes('/api/reports'), false)
    await noOverflow(page, 'no process measurements')
  } finally {
    await page.context().close()
  }
}

async function checkTotals(browser, origin, problems, demo) {
  const state = quietState(demo)
  state.interval = 60000
  state.started = state.at / 1000 - 7200
  state.range = 300000
  Object.assign(state.summary, {seconds: 300, added: 5, updated: 9, completed: 4,
    batches: 3, queueFull: 1, limitRejected: 0, unavailable: 2})
  Object.assign(state.lifetime, {added: 137, updated: 66, completed: 101, batches: 80,
    queueFull: 8, limitRejected: 12, unavailable: 4, suppressed: 10})
  const {page, hits} = await openPage(browser, origin, problems, {width: 1360, height: 900}, {state})
  await page.goto(origin + '/#overview?range=5m')
  const compare = page.getByRole('button', {name: 'Compare totals'})
  const dialog = page.getByRole('dialog', {name: 'Compare totals'})
  const table = dialog.getByRole('table', {name: 'Range and startup totals'})
  const values = label => table.getByRole('rowheader', {name: label, exact: true}).locator('..').locator('td').allInnerTexts()
  await compare.press('Enter')
  await table.waitFor()
  assert.deepEqual(await table.getByRole('columnheader').allTextContents(), ['Count', 'Last 5m', 'Since start'])
  assert.equal(await dialog.locator('.count-scope strong').innerText(), 'All pipelines')
  assert.deepEqual(await values('Check-ins'), ['14', '203'])
  assert.deepEqual(await values('Completed'), ['4', '101'])
  assert.deepEqual(await values('Startup suppression'), ['0', '10'])
  assert.deepEqual(await values('Processed'), ['3', '80'])
  assert.deepEqual(await values('Queue full'), ['1', '8'])
  assert.deepEqual(await values('ID limit reached'), ['0', '12'])
  assert.deepEqual(await values('Unavailable or unconfirmed'), ['2', '4'])
  assert.equal(hits.filter(path => path === '/api/state').length, 1)
  await page.keyboard.press('Escape')
  assert.equal(await page.evaluate(() => document.activeElement.id), 'compare-totals')
  await page.setViewportSize({width: 320, height: 700})
  const name = 'builds & <release> / ' + 'δ'.repeat(80)
  state.selected = name
  state.pipelines[0].name = name
  state.gaps = 1
  state.recentGaps = [{reason: 'restart', from: state.at - 5000, to: state.at}]
  Object.assign(state.summary, {seconds: 295, completed: 104})
  state.lifetime.queueFull = 2 ** 53
  state.lifetime.expired = 14592036
  const params = new URLSearchParams({pipeline: name, range: '5m'})
  await loadState(page, '5m', name, () => page.goto(origin + '/#pipelines?' + params))
  await compare.click()
  assert.equal(await dialog.locator('.count-scope strong').innerText(), name)
  assert.equal(await dialog.locator('release').count(), 0)
  assert.deepEqual(await values('Completed'), ['104', '101'])
  assert.deepEqual(await values('Queue full'), ['1', 'Out of range'])
  assert.deepEqual(await values('Expired'), ['0', '14,592,036'])
  await dialog.getByText(/browser cannot display the exact integer/).waitFor()
  await dialog.getByText(/before a restart or counter reset/).waitFor()
  assert.ok(await dialog.evaluate(d => d.scrollWidth === d.clientWidth))
  assert.ok(await table.evaluate(d => d.scrollWidth <= d.clientWidth + 1))
  await page.keyboard.press('Escape')
  state.selected = ''
  state.gaps = 0
  state.recentGaps = undefined
  state.summary.seconds = 0
  state.lifetime.queueFull = 8
  await loadState(page, '5m', '', () => page.goto(origin + '/#connection?range=5m'))
  await compare.click()
  await dialog.getByText(/Waiting for two good samples/).waitFor()
  assert.equal(await dialog.locator('.notice.warn').count(), 0)
  assert.deepEqual(await values('Check-ins'), ['—', '203'])
  assert.deepEqual(await values('ID limit reached'), ['—', '12'])
  assert.equal(hits.filter(path => path === '/api/state').length, 3)
  assert.ok(!hits.includes('/api/reports'))
  await page.context().close()
}

async function checkTimings(browser, origin, problems, demo) {
  const state = quietState(demo)
  Object.assign(state.summary, {seconds: 885, batches: 20000, p95: .5})
  state.interval = 60000
  state.gaps = 1
  state.timings = {upperSeconds: [.000001, .00005, .001, .5, 1], atMost: [1, 5000, 17000, 19000, 19999]}
  const {page, hits} = await openPage(browser, origin, problems, {width: 1440, height: 1000}, {state})
  await page.goto(origin + '/#pipelines')
  const show = page.getByRole('button', {name: 'Time breakdown'})
  await show.waitFor()
  const requests = hits.length
  assert.equal(await show.getAttribute('aria-haspopup'), 'dialog')
  await show.press('Enter')
  const dialog = page.getByRole('dialog', {name: 'Batch processing times'})
  const choice = dialog.getByRole('combobox', {name: 'Batches over'})
  const rows = dialog.locator('tbody tr')
  const result = async (counts, share, bands) => {
    assert.equal(await dialog.locator('output strong').innerText(), counts)
    assert.equal(await dialog.locator('output span').innerText(), share)
    assert.equal(await dialog.locator('tr.over').count(), bands)
    assert.equal(await dialog.locator('tr.boundary').count(), 1)
  }
  assert.equal(await choice.inputValue(), '2')
  assert.match(await dialog.locator('.count-scope').innerText(), /All pipelines.*14m 45s observed · 1 gap/s)
  assert.deepEqual(await rows.locator('th').allInnerTexts(),
    ['≤ 1 µs', '1–50 µs', '50 µs–1 ms', '1–500 ms', '500 ms–1 s', '> 1 s'])
  assert.deepEqual(await rows.locator('.timing-amount').allInnerTexts(), ['1', '4,999', '12,000', '2,000', '999', '1'])
  await result('3,000 of 20,000', '15%', 3)
  await choice.press('Home')
  await result('19,999 of 20,000', '>99.99%', 5)
  await choice.press('End')
  await result('1 of 20,000', '<0.01%', 1)
  assert.equal(hits.length, requests)
  await page.keyboard.press('Escape')
  await dialog.waitFor({state: 'hidden'})
  assert.equal(await page.evaluate(() => document.activeElement.id), 'batch-times')

  // An update already in flight can replace the opener under a modal.
  // Freeze the comparison and put Escape back on the new button.
  let release
  const hold = new Promise(ok => { release = ok })
  await page.route(url => url.pathname === '/api/state', async route => {
    await hold
    await route.fulfill({json: state})
  }, {times: 1})
  await Promise.all([page.waitForRequest(r => isState(r, '15m')), page.locator('#refresh').click()])
  const opener = await show.elementHandle()
  await show.press('Enter')
  await choice.press('End')
  state.timings.atMost[4] = 20000
  await loadState(page, '15m', '', release)
  await opener.waitForElementState('hidden')
  await result('1 of 20,000', '<0.01%', 1)
  await page.keyboard.press('Escape')
  await page.waitForFunction(() => !document.getElementById('detailBody').childElementCount)
  assert.equal(await page.evaluate(() => document.activeElement.id), 'batch-times')

  const reopen = async () => {
    await page.reload()
    await show.click()
    await dialog.waitFor()
  }
  state.timings = {upperSeconds: [.00001, .00002], atMost: [0, 20000]}
  await reopen()
  assert.equal(await choice.inputValue(), '1')
  await result('0 of 20,000', '0%', 1)
  for (const counts of [[4, 3], [1, 20001], [1], null]) {
    state.timings.atMost = counts
    await reopen()
    await dialog.getByText('Timing counts unavailable').waitFor()
    assert.equal(await choice.count(), 0)
  }
  state.summary.batches = 0
  state.timings = {upperSeconds: [.001], atMost: [0]}
  await reopen()
  await dialog.getByText('No batches processed').waitFor()
  state.summary.seconds = 0
  delete state.timings
  await reopen()
  await dialog.getByText('Waiting for two good samples').waitFor()
  await page.context().close()

  const {page: phone} = await openPage(browser, origin, problems, {width: 320, height: 760}, {touch: true})
  const selected = 'github-checks'
  const data = await loadState(phone, '5m', selected,
    () => phone.goto(origin + '/#pipelines?pipeline=' + selected + '&range=5m'))
  await phone.locator('#batch-times').tap()
  const detail = phone.locator('#detail')
  assert.equal(await detail.locator('.count-scope strong').innerText(), selected)
  const index = data.timings.upperSeconds.indexOf(.001)
  assert.ok(index >= 0)
  const count = data.summary.batches - data.timings.atMost[index]
  assert.equal(await detail.locator('output strong').innerText(), count + ' of ' + data.summary.batches)
  assert.ok(await detail.evaluate(el => el.scrollWidth <= el.clientWidth))
  await detail.locator('#close').tap()
  await noOverflow(phone, 'batch timing bands')
  await phone.context().close()
}

async function checkBatches(browser, origin, problems, demo) {
  const fixture = quietState(demo)
  fixture.pipelines = ['big', 'empty', 'small', 'waiting'].map(name =>
    ({...fixture.pipelines[0], name, definition: undefined, seconds: 900}))
  Object.assign(fixture.pipelines[0], {added: 10, updated: 6, batches: 1, rate: 16 / 900})
  Object.assign(fixture.pipelines[2], {added: 5, updated: 7, batches: 4, rate: 12 / 900, queueFull: 2})
  fixture.pipelines[3].seconds = 0
  Object.assign(fixture.summary, {added: 15, updated: 13, batches: 5, seconds: 900, queueFull: 2})
  Object.assign(fixture.lifetime, {added: 145, updated: 95, batches: 20})
  fixture.interval = 60000
  const {page, hits} = await openPage(browser, origin, problems, {width: 1440, height: 1000}, {state: fixture})
  await page.goto(origin + '/#pipelines')
  const choice = page.locator('#view-batches')
  await choice.press('Enter')
  assert.equal(await choice.getAttribute('aria-pressed'), 'true')
  assert.equal(await page.evaluate(() => document.activeElement.id), 'view-batches')
  assert.match(page.url(), /#pipelines\?table=batches$/)
  const rows = page.locator('table.pipelines tbody tr')
  const order = () => rows.locator('.name').allTextContents()
  const values = i => rows.nth(i).locator('td:not(.state)').allInnerTexts()
  assert.deepEqual(await order(), ['small', 'big', 'empty', 'waiting'])
  assert.deepEqual(await values(0), ['4', '<0.01', '12', '3', '—', '0'])
  assert.deepEqual(await values(2), ['0', '0', '0', '—', '—', '0'])
  assert.deepEqual(await values(3), ['—', '—', '—', '—', '—', '0'])
  const mean = page.locator('dt').filter({hasText: 'Check-ins per batch'}).locator('+ dd')
  assert.equal(await mean.innerText(), '5.6') // 28 / 5, not the average of 16 and 3.
  await page.locator('#sort-mean').click()
  assert.deepEqual(await order(), ['big', 'small', 'empty', 'waiting'])
  await page.locator('#view-events').click()
  assert.equal(await page.locator('th[aria-sort]').innerText(), 'Incomplete ↓')
  assert.equal(await page.locator('.loss').count(), 0)
  await choice.click()
  assert.deepEqual(await order(), ['big', 'small', 'empty', 'waiting'])
  assert.equal(hits.filter(path => path === '/api/state').length, 1)
  await page.locator('#sort-batchRate').click()
  assert.deepEqual(await order(), ['small', 'big', 'empty', 'waiting'])
  await noOverflow(page, 'batch sorting')
  await loadState(page, '5m', '', () => page.locator('[data-range="5m"]').click())
  await page.reload()
  assert.equal(await choice.getAttribute('aria-pressed'), 'true')
  assert.match(page.url(), /#pipelines\?range=5m&table=batches$/)
  await page.setViewportSize({width: 320, height: 760})
  const mobile = page.locator('#mobile-sort')
  assert.equal(await mobile.inputValue(), 'mean')
  await mobile.selectOption('checkins')
  assert.deepEqual(await order(), ['big', 'small', 'empty', 'waiting'])
  await page.locator('#direction').click()
  assert.deepEqual(await order(), ['empty', 'small', 'big', 'waiting'])
  await noOverflow(page, 'batch sorting on a phone')
  await page.getByRole('link', {name: 'Overview'}).click()
  await page.locator('.totals').waitFor()
  assert.equal(await mean.innerText(), '12')
  assert.equal(await choice.count(), 0)
  assert.equal(await page.locator('#mobile-sort').inputValue(), 'incomplete')
  await page.context().close()
}

async function checkCapacityTable(browser, origin, problems, demo) {
  const state = quietState(demo)
  state.interval = 60000
  state.configured = 0
  const base = {...state.pipelines[0], seconds: 120, definition: undefined}
  const file = {...demo.pipelines[0].definition, max_tracked_events: 37, max_seconds_to_reach_end: 90}
  state.pipelines = [
    {name: 'unknown', tracked: 5, seconds: 0},
    {name: 'uncapped', tracked: 4, trackingWindow: 300, trackingLimit: 0, definition: file},
    {name: 'signup', tracked: 4, definition: file, trackingWindow: 75},
    {name: 'full', tracked: 4, trackingLimit: 4, trackingWindow: 75, limitRejected: 1},
    {name: 'tiny', tracked: 1, trackingLimit: 100000},
    {name: 'large', tracked: 99999, trackingLimit: 100000},
    {name: 'idle', tracked: 0, trackingLimit: 4, queued: 1},
    {name: 'wrong', tracked: 40, definition: file},
    {name: 'huge', tracked: 1, trackingLimit: 2 ** 63},
  ].map(values => ({...base, ...values}))
  const {page, hits} = await openPage(browser, origin, problems, {width: 1440, height: 960}, {state})
  await page.goto(origin + '/#pipelines?table=constructor')
  const choice = page.locator('#view-capacity')
  await page.locator('#view-events[aria-pressed=true]').waitFor()
  await choice.press('Enter')
  assert.match(page.url(), /#pipelines[?]table=capacity$/)
  assert.equal(await page.evaluate(() => document.activeElement.id), 'view-capacity')
  const rows = page.locator('table.pipelines tbody tr')
  const order = () => rows.locator('.name').allTextContents()
  const row = name => rows.filter({has: page.locator('#row-' + name)})
  const values = name => row(name).locator('td:not(.state)').allInnerTexts()
  const unknown = ['huge', 'uncapped', 'unknown', 'wrong']
  const capped = ['full', 'large', 'signup', 'tiny', 'idle']
  assert.deepEqual(await order(), [...capped, ...unknown])
  assert.deepEqual(await values('full'), ['100%', '4', '4\nServer', '0', '1m 15s\nServer', '0', '1'])
  assert.deepEqual(await values('signup'), ['10.81%', '4', '37\nFile', '33', '1m 15s\nServer', '0', '0'])
  assert.deepEqual(await values('uncapped'), ['—', '4', 'Uncapped\nServer', '—', '5m\nServer', '0', '0'])
  assert.deepEqual(await values('unknown'), ['—', '5', 'Unknown', '—', 'Unknown', '0', '—'])
  assert.equal((await values('tiny'))[0], '<0.01%')
  assert.equal((await values('large'))[0], '>99.99%')
  assert.equal((await values('idle'))[0], '0%')
  assert.equal(await rows.locator('.loss').count(), 1)
  const refusal = row('full').getByRole('link', {name: '1 ID refusal. Check intake for full'})
  assert.equal(await refusal.getAttribute('href'), '#overview?pipeline=full&chart=intake')
  assert.equal(await rows.locator('a.refusal-count').count(), 1)
  assert.equal(await row('full').getByRole('link').count(), 1)
  for (const name of unknown) {
    assert.equal((await values(name))[3], '—')
    assert.equal(await row(name).locator('progress').count(), 0)
  }
  await page.locator('#pause').click()
  assert.equal((await values('full'))[2], '4\nLast sample')
  assert.equal((await values('signup'))[2], '37\nFile')
  await page.locator('#sort-occupied').click()
  assert.deepEqual(await order(), [...[...capped].reverse(), ...unknown])
  await page.locator('#sort-free').click()
  const freeOrder = ['tiny', 'signup', 'idle', 'large', 'full', ...unknown]
  assert.deepEqual(await order(), freeOrder)
  await page.locator('#view-batches').click()
  await choice.click()
  assert.deepEqual(await order(), freeOrder)
  assert.equal(hits.filter(path => path === '/api/state').length, 1)
  await loadState(page, '5m', '', () => page.locator('[data-range="5m"]').click())
  await page.reload()
  assert.equal(await choice.getAttribute('aria-pressed'), 'true')
  assert.match(page.url(), /#pipelines[?]range=5m&table=capacity$/)
  for (const width of [820, 375, 320]) {
    await page.setViewportSize({width, height: 740})
    await noOverflow(page, 'capacity table')
    assert.equal(await page.locator('.pipeline-list .scroll').evaluate(el => el.scrollWidth - el.clientWidth), 0)
    assert.ok(await page.locator('#mobile-sort').isVisible())
  }
  await page.locator('#mobile-sort').selectOption('free')
  assert.deepEqual(await order(), freeOrder)
  await page.locator('#direction').click()
  assert.deepEqual(await order(), [...freeOrder.slice(0, 5).reverse(), ...unknown])
  await row('full').getByRole('button').click()
  await page.locator('.capacity-bar').waitFor()
  assert.match(page.url(), /#pipelines[?]pipeline=full&range=5m&table=capacity$/)
  await page.locator('#all-pipelines').click()
  assert.equal(await choice.getAttribute('aria-pressed'), 'true')
  assert.equal(await page.locator('#mobile-sort').inputValue(), 'free')
  // A refusal brings the right pipeline and range to the intake chart.
  // The browser Back link returns to the selected table and sort.
  const destination = '#overview?pipeline=full&range=5m&chart=intake'
  assert.equal(await refusal.getAttribute('href'), destination)
  // A more recent queue rejection and a quiet tail must not hide the
  // actual reason that brought the user here from the refusal count.
  const end = Math.floor(state.at / 30000) * 30000
  state.at = end + 125
  state.barPeriod = 30000
  Object.assign(state.summary, {queueFull: 2, limitRejected: 1})
  state.points = [[-30000, 1], [0, 2], [125, 0]].map(([offset, rejected]) => ({
    at: end + offset, rejected, incomplete: 0, rate: 0, completeRate: 0,
  }))
  state.intake = [
    {through: end, pipeline: 'full', limitRejected: 0, queueFull: 2, unavailable: 0},
    {through: end - 30000, pipeline: 'full', limitRejected: 1, queueFull: 0, unavailable: 0},
  ]
  await page.setViewportSize({width: 320, height: 640})
  await loadState(page, '5m', 'full', () => refusal.press('Enter'))
  assert.equal(new URL(page.url()).hash, destination)
  assert.equal(await page.locator('#chart-metric').inputValue(), 'rejected')
  const cursorVisible = () => page.getByRole('slider').evaluate(slider => {
    const rect = slider.getBoundingClientRect()
    return document.activeElement === slider && rect.top >= 0 && rect.bottom <= innerHeight
  })
  assert.ok(await cursorVisible(), 'The first tap or keypress brings the chart into view')
  const slider = page.getByRole('slider')
  const dialog = page.getByRole('dialog', {name: 'Intake issues'})
  assert.equal(await slider.getAttribute('data-at'), String(end - 30000))
  await slider.press('Enter')
  await dialog.getByText('ID limit reached · 1', {exact: true}).waitFor()
  await page.keyboard.press('Escape')
  const status = row('full').getByRole('link', {name: 'At limit. Check intake for full'})
  assert.equal(await status.getAttribute('href'), destination)
  await status.scrollIntoViewIfNeeded()
  await status.press('Enter')
  assert.ok(await cursorVisible(), 'Following a link to the current view keeps the chart on screen')
  assert.equal(await slider.getAttribute('data-at'), String(end))
  await slider.press('Enter')
  await dialog.getByText('Queue full · 2', {exact: true}).waitFor()
  await page.keyboard.press('Escape')
  await loadState(page, '5m', '', () => page.goBack())
  assert.equal(await choice.getAttribute('aria-pressed'), 'true')
  assert.equal(await page.locator('#mobile-sort').inputValue(), 'free')
  assert.equal(await hits.includes('/api/reports'), false)
  await page.context().close()
}

async function checkLiveCursor(page) {
  const chart = page.getByRole('slider')
  await chart.focus()
  await chart.press('ArrowLeft')
  const stamp = await chart.getAttribute('data-at')
  assert(Number(stamp) > 0)
  const updated = await page.locator('#updated').innerText()
  await page.waitForFunction(old => document.getElementById('updated').innerText !== old, updated, {timeout: 9000})
  assert.equal(await page.evaluate(() => document.activeElement.dataset.at), stamp)
  await page.locator('.tooltip').waitFor()
  await chart.press('Escape')
}

async function checkActivityBars(browser, origin, problems, demo) {
  const fixture = quietState(demo)
  const end = Math.floor(demo.at / 30000) * 30000
  fixture.at = end
  fixture.gaps = 2
  Object.assign(fixture.summary, {incomplete: 5, queueFull: 1, limitRejected: 2, unavailable: 3,
    added: 15, updated: 13, batches: 5})
  fixture.batchBars = [
    {through: end - 30000, checkins: 11, batches: 2},
    {through: end, checkins: 17, batches: 3},
  ]
  // A gap-only interval, a partial interval ending on the boundary
  // and a full interval with three samples. Counters on gap points
  // are deliberately nonzero to catch accidental inclusion.
  fixture.points = [
    [-60000, 99, 99, true], [-45000, 99, 99, true], [-30000, 2, 0],
    [-29999, 1, 1], [-15000, 1, 2], [0, 1, 3],
  ].map(([offset, incomplete, rejected, gap]) =>
    ({at: end + offset, rate: 0, completeRate: 0, incomplete, rejected, gap}))
  const {page} = await openPage(browser, origin, problems, {width: 320, height: 770}, {state: fixture})
  await page.goto(origin)
  const metric = page.getByRole('combobox', {name: 'Chart metric'})
  await metric.selectOption('incomplete')
  await page.getByText('5 IDs · 30s bars').waitFor()
  assert.equal(await page.locator('.plot .bar').count(), 2)
  assert.equal(await page.locator('.plot .partial').count(), 2)
  const slider = page.getByRole('slider')
  assert.equal(await slider.getAttribute('aria-valuemax'), '3')
  await slider.press('Home')
  assert.match(await slider.getAttribute('aria-valuetext'), /Sample gap/)
  await slider.press('ArrowRight')
  assert.match(await slider.getAttribute('aria-valuetext'), /2 incomplete IDs\n1 sample · Partial data/)
  await slider.press('End')
  assert.match(await slider.getAttribute('aria-valuetext'), /3 incomplete IDs\n3 samples$/)
  await slider.press('Enter')
  assert.equal(await page.locator('#inspect-tip').count(), 0, 'No log file for drill-down')
  assert.equal(await slider.getAttribute('data-at'), String(end))
  await noOverflow(page, 'incomplete chart')
  await metric.selectOption('rejected')
  await page.getByText('6 batches · 30s bars').waitFor()
  assert.equal(await page.locator('.plot .bar').count(), 1)
  await slider.press('End')
  assert.match(await slider.getAttribute('aria-valuetext'), /6 batches refused or unconfirmed/)
  await noOverflow(page, 'intake chart')
  fixture.at += 125
  fixture.points.push({at: fixture.at, rate: 0, completeRate: 0, incomplete: 0, rejected: 0})
  await page.evaluate(() => document.getElementById('refresh').click())
  await page.getByRole('slider').and(page.locator('[aria-valuemax="4"]')).waitFor()
  assert.equal(await metric.inputValue(), 'rejected')
  assert.equal(await page.evaluate(() => document.activeElement.dataset.at), String(end))
  await slider.press('ArrowRight')
  assert.match(await slider.getAttribute('aria-valuetext'), /0 batches refused or unconfirmed/)
  assert.match(await slider.getAttribute('aria-valuetext'), /\.000 – .+\.125/)
  const area = await slider.boundingBox()
  await page.mouse.click(area.x + 65, area.y + 20)
  await page.locator('.tooltip').waitFor({state: 'hidden'})
  const last = await page.locator('.plot .zero').last().boundingBox()
  await page.mouse.move(last.x + last.width / 2, last.y)
  await page.locator('.tooltip').waitFor({state: 'visible'})
  assert.match(await slider.getAttribute('aria-valuetext'), /\.000 – .+\.125/)
  await metric.selectOption('batches')
  await page.getByText('5.6 check-ins/batch · 30s bars').waitFor()
  assert.equal(await page.locator('.plot .bar').count(), 2)
  assert.equal(await page.locator('.plot .partial').count(), 2)
  assert.equal(await page.locator('.plot .zero').count(), 0)
  await slider.press('Home')
  assert.match(await slider.getAttribute('aria-valuetext'), /Sample gap/)
  await slider.press('ArrowRight')
  assert.match(await slider.getAttribute('aria-valuetext'), /5.5 check-ins\/batch\n11 check-ins in 2 batches\n1 sample · Partial data/)
  await slider.press('ArrowRight')
  assert.match(await slider.getAttribute('aria-valuetext'), /5.667 check-ins\/batch\n17 check-ins in 3 batches/)
  await slider.press('End')
  assert.match(await slider.getAttribute('aria-valuetext'), /No processed batches\n1 sample/)
  assert.equal(await page.locator('.plot .ring').getAttribute('visibility'), 'hidden')
  assert.match(page.url(), /#overview\?chart=batches$/)
  await slider.press('Enter')
  assert.equal(await page.locator('#inspect-tip').count(), 0)
  await noOverflow(page, 'batch size at 320px')
  await page.reload()
  await page.locator('.plot .bar').first().waitFor()
  assert.equal(await metric.inputValue(), 'batches')
  await metric.selectOption('throughput')
  assert.equal(await page.locator('.plot .partial').count(), 0)
  assert.equal(await slider.getAttribute('aria-valuemax'), '7')
  await page.context().close()
}

async function checkBatchTouch(browser, origin, problems, demo) {
  const state = quietState(demo)
  const edge = Math.floor(demo.at / 30000) * 30000
  state.at = edge + 125
  const first = state.at - state.range + 30000 - 125
  state.points = [first, edge, state.at].map(at => ({at, rate: 1, completeRate: 1, rejected: 0, incomplete: 0}))
  state.batchBars = [{through: first, checkins: 52, batches: 13}, {through: edge, checkins: 1, batches: 1}]
  Object.assign(state.summary, {added: 53, batches: 14})
  const {page} = await openPage(browser, origin, problems, {width: 320, height: 760}, {state, touch: true})
  await page.goto(origin + '/#overview?chart=batches')
  const slider = page.getByRole('slider')
  const tooltip = page.locator('.tooltip')
  await slider.scrollIntoViewIfNeeded()
  const tapBar = async index => {
    const bar = await page.locator('.plot .bar').nth(index).boundingBox()
    await page.touchscreen.tap(bar.x + bar.width / 2, bar.y + 2)
    await tooltip.waitFor({state: 'visible'})
    assert.equal(await slider.getAttribute('aria-valuetext'), await tooltip.innerText())
  }
  await tapBar(0)
  assert.match(await tooltip.innerText(), /\.125 – .+\.000\n4 check-ins\/batch\n52 check-ins in 13 batches/)
  const prior = await slider.elementHandle()
  await loadState(page, '15m', '', () => page.evaluate(() => document.getElementById('refresh').click()))
  await prior.waitForElementState('hidden')
  await page.waitForFunction(() => document.activeElement.classList.contains('cursor') &&
    document.querySelector('.tooltip')?.textContent.includes('52 check-ins'))
  assert.equal(await tooltip.isVisible(), true)
  await tapBar(1)
  assert.match(await tooltip.innerText(), /\n1 check-in in 1 batch\n/)
  await page.locator('.legend').tap()
  await tooltip.waitFor({state: 'hidden'})
  await slider.scrollIntoViewIfNeeded()
  await tapBar(0)
  await slider.press('Escape')
  await tooltip.waitFor({state: 'hidden'})
  await noOverflow(page, 'touch batch size interval')
  await page.context().close()
}

async function checkServerCapacity(browser, origin, problems, demo) {
  const state = quietState(structuredClone(demo))
  state.selected = catalog
  state.interval = 60000
  state.summary.tracked = 20
  const row = state.pipelines.find(p => p.name === catalog)
  row.tracked = row.trackingLimit = 20
  row.trackingWindow = 90
  const file = row.definition
  file.max_tracked_events = 12
  file.max_seconds_to_reach_end = 300
  const {page} = await openPage(browser, origin, problems, {width: 320, height: 740}, {state})
  await page.goto(origin + '/#overview?pipeline=' + catalog)
  await page.getByText('20 capacity', {exact: true}).waitFor()
  await page.getByText('At limit', {exact: true}).waitFor()
  assert.equal(await page.locator('#status').getByText(/exceed/).count(), 0)
  await page.locator('table.pipelines .row-link').filter({hasText: catalog}).click()
  const card = page.locator('.capacity')
  const source = card.locator('.tracking-source')
  const window = page.locator('#window-seconds')
  const limit = card.locator('progress')
  const rate = page.locator('#new-rate')
  const note = card.locator('.notice')
  async function refresh() {
    const old = await page.locator('#content').first().evaluateHandle(n => n.firstElementChild)
    await page.locator('#refresh').click()
    await page.waitForFunction(n => !n.isConnected, old)
    await old.dispose()
  }
  assert.equal(await source.innerText(), 'Server · Window 1m 30s')
  assert.equal(await window.inputValue(), '90')
  assert.equal(await limit.getAttribute('max'), '20')
  assert.equal(await limit.getAttribute('value'), '20')
  assert.match(await note.innerText(), /window of 5m and a limit of 12 IDs/)
  await noOverflow(page, 'server and file capacity conflict')
  await rate.fill('2')
  await window.fill('12')
  row.trackingLimit = 50
  row.trackingWindow = 120
  state.problem = 'Scrape failed'
  await refresh()
  assert.equal(await source.innerText(), 'Last sample · Window 2m')
  assert.equal(await window.inputValue(), '12')
  assert.match(await page.locator('#estimate').innerText(), /24 slots.*26 below/)
  await page.locator('#reset-estimate').click()
  assert.equal(await window.inputValue(), '120')

  delete state.problem
  row.trackingLimit = 0
  await refresh()
  await card.getByText('No ID limit', {exact: true}).waitFor()
  assert.equal(await limit.count(), 0)
  await rate.fill('200')
  assert.match(await page.locator('#estimate').innerText(), /24,000 slots.*before burst/)
  assert.equal(await page.locator('#status').getByText(/exceed/).count(), 0)
  delete row.definition
  await refresh()
  assert.equal(await note.count(), 0)
  assert.equal(await source.innerText(), 'Server · Window 2m')
  await noOverflow(page, 'uncapped metrics alone')
  delete row.trackingLimit
  await refresh()
  await card.getByText('Limit unknown').waitFor()
  row.trackingLimit = 25
  delete row.trackingWindow
  await refresh()
  await page.locator('#reset-estimate').click()
  assert.equal(await window.inputValue(), '')
  assert.match(await source.innerText(), /Window · Unknown.*Limit · Server/)
  await window.fill('10')
  await rate.fill('1.5')
  assert.match(await page.locator('#estimate').innerText(), /15 slots.*10 below/)
  row.definition = file
  await refresh()
  assert.match(await source.innerText(), /Window · File.*Limit · Server/)
  assert.equal(await limit.getAttribute('max'), '25')
  await page.locator('#reset-estimate').click()
  assert.equal(await window.inputValue(), '300')
  row.trackingWindow = 2 ** 64
  await refresh()
  await page.getByText('Check the configuration', {exact: true}).waitFor()
  assert.equal(await limit.count(), 0)
  row.tracked = state.summary.tracked = 1
  delete row.trackingWindow
  delete row.trackingLimit
  await refresh()
  assert.equal(await source.innerText(), 'File · Window 5m')
  assert.equal(await limit.getAttribute('max'), '12')
  await page.context().close()
}

async function checkLogging(browser, origin, problems, demo) {
  const state = quietState(structuredClone(demo))
  const row = state.pipelines.find(p => p.name === catalog)
  state.selected = catalog
  state.interval = 60000
  row.definition.log_metadata = false
  const {page} = await openPage(browser, origin, problems, {width: 320, height: 720}, {state})
  await page.goto(origin + '/#pipelines?pipeline=' + catalog)
  const table = page.getByRole('table', {name: 'Logging settings'})
  const warning = page.locator('.log-output .notice')
  async function inspect(headings, values) {
    await table.waitFor()
    assert.deepEqual(await table.getByRole('columnheader').allTextContents(), headings)
    assert.deepEqual(await table.getByRole('cell').allTextContents(), values)
    assert(await table.evaluate(t => t.scrollWidth <= t.parentElement.clientWidth))
    await noOverflow(page, 'pipeline logging settings')
  }
  async function refresh() {
    const old = await table.elementHandle()
    await page.locator('#refresh').click()
    await page.waitForFunction(node => !node.isConnected, old)
  }
  const headings = ['Log output', 'Server', 'File']
  await inspect(headings, ['Unknown', 'On', 'Unknown', 'Off'])
  assert.match(await warning.innerText(), /Older servers/)
  row.metadataLogging = true
  row.completionLogging = false
  await refresh()
  await inspect(headings, ['Off', 'On', 'On', 'Off'])
  assert.equal(await table.locator('.loss').count(), 2)
  assert.match(await warning.innerText(), /disagree/)
  state.problem = 'Scrape failed'
  row.completionLogging = true
  row.metadataLogging = false
  await refresh()
  await inspect(['Log output', 'Last sample', 'File'], ['On', 'On', 'Off', 'Off'])
  assert.equal(await warning.count(), 0)
  delete state.problem
  delete row.completionLogging
  const definition = row.definition
  delete row.definition
  await page.setViewportSize({width: 1440, height: 1000})
  await refresh()
  await inspect(['Log output', 'Server'], ['Unknown', 'Off'])
  assert.equal(await warning.count(), 0)
  state.demo = true
  row.definition = definition
  await refresh()
  await inspect(['Log output', 'Demo'], ['On', 'Off'])

  state.demo = false
  state.log = {enabled: true, lookup: true, count: 0}
  definition.log_completions = false
  await page.goto(origin + '/#reports?pipeline=' + catalog)
  for (const value of [undefined, true, false]) {
    row.completionLogging = value
    await page.reload()
    await page.locator('#lookup-open').click()
    const input = page.locator('#lookup-id')
    await input.fill('12345678-abcd-4123-8000-000000000000')
    await input.press('Enter')
    const dialog = page.locator('#lookup')
    await dialog.getByText('No matching reports').waitFor()
    const copy = await dialog.innerText()
    assert.equal(copy.includes('The last server sample'), value === false)
    assert.equal(copy.includes('The file turns off'), value === undefined)
    await dialog.press('Escape')
  }
  await page.context().close()
}

async function checkSampleGaps(browser, origin, problems, demo) {
  const state = quietState(demo)
  const odd = 'exports & <img> / Δ ' + 'z'.repeat(55)
  state.pipelines[0].name = odd
  state.interval = 60000
  state.gaps = 9
  state.grafana = 'https://grafana.example.invalid/d/test?var-job=demo&var-instance=local'
  state.at = Math.floor(state.at / 1000) * 1000 + 125
  state.recentGaps = ['counter', 'restart', 'delay', 'scrape', 'buckets', 'missing'].map((reason, i) => ({
    from: state.at - 500000 - (i + 1) * 30000, to: state.at - 500000 - i * 30000, reason,
    ...(i === 0 && {pipeline: odd, affected: 2}),
  }))
  const {page, hits} = await openPage(browser, origin, problems, {width: 320, height: 730}, {state, touch: true})
  await page.goto(origin + '/#reports')
  const trigger = page.locator('#show-gaps')
  await trigger.press('Enter')
  const dialog = page.getByRole('dialog', {name: 'Skipped intervals'})
  await dialog.waitFor()
  const items = dialog.getByRole('listitem')
  assert.equal(await items.count(), 6)
  assert.deepEqual(await dialog.locator('h3').allTextContents(), [
    'Counter decreased', 'Process start time changed', 'Samples arrived late',
    'Collection was interrupted', 'Histogram boundaries changed', 'Pipeline missing from a sample',
  ])
  assert.match(await dialog.innerText(), /Latest 6 of 9 intervals/)
  assert.match(await items.first().innerText(), /\.125/)
  assert.match(await items.first().innerText(), /first of 2 affected pipelines/)
  assert.equal(await dialog.locator('img').count(), 0)
  const jump = items.first().locator('a')
  const params = new URL(await jump.getAttribute('href')).searchParams
  assert.equal(params.get('var-job'), 'demo')
  assert.equal(params.get('var-instance'), 'local')
  assert.equal(params.get('var-pipeline'), odd)
  assert.equal(Number(params.get('to')), state.recentGaps[0].to + 450000)
  assert.equal(Number(params.get('to')) - Number(params.get('from')), 900000)
  assert.equal(await jump.getAttribute('rel'), 'noopener noreferrer')
  assert.ok(await dialog.evaluate(el => el.scrollWidth === el.clientWidth))
  await noOverflow(page, 'gap details')
  await page.keyboard.press('Escape')
  await dialog.waitFor({state: 'hidden'})
  assert.equal(await page.evaluate(() => document.activeElement.id), 'show-gaps')
  assert.equal(hits.filter(path => path === '/api/state').length, 1)
  await trigger.tap()
  await loadState(page, '15m', odd, () => items.first().locator('button').tap())
  await page.locator('#chart-metric').waitFor()
  await dialog.waitFor({state: 'hidden'})
  await page.context().close()
}

async function checkIntake(browser, origin, problems, demo) {
  const state = quietState(demo)
  const end = Math.floor(demo.at / 30000) * 30000
  state.at = end + 125
  state.gaps = 1
  state.barPeriod = 30000
  state.grafana = 'https://grafana.example.invalid/d/test?var-job=demo'
  Object.assign(state.summary, {queueFull: 3, limitRejected: 2, unavailable: 1})
  state.points = [
    [-30000, 0], [-25000, 50, true], [-15000, 2], [0, 3], [125, 1],
  ].map(([offset, rejected, gap]) => ({at: end + offset, rejected, gap, incomplete: 0, rate: 0, completeRate: 0}))
  const odd = 'orders δ & <orders> / ' + 'a'.repeat(75)
  state.pipelines[0] = {...state.pipelines[0], name: odd}
  state.intake = [
    {through: end, pipeline: release, queueFull: 0, limitRejected: 2, unavailable: 0},
    {through: end, pipeline: odd, queueFull: 3, limitRejected: 0, unavailable: 0},
    {through: state.at, pipeline: release, queueFull: 0, limitRejected: 0, unavailable: 1},
  ]
  const {page, hits} = await openPage(browser, origin, problems, {width: 320, height: 800}, {state, touch: true})
  await page.goto(origin + '/#overview?chart=intake')
  const slider = page.getByRole('slider')
  const dialog = page.getByRole('dialog', {name: 'Intake issues'})
  const picker = page.locator('#chart-metric')
  assert.equal(await picker.inputValue(), 'rejected')
  const latest = page.getByRole('button', {name: 'Latest issue'})
  await latest.press('Enter')
  await dialog.getByText('Unavailable or unconfirmed · 1', {exact: true}).waitFor()
  await page.keyboard.press('Escape')
  assert.equal(await page.evaluate(() => document.activeElement.id), 'latest-intake')
  await slider.press('Home')
  await slider.press('Enter')
  assert.equal(await dialog.count(), 0)
  await slider.press('ArrowRight')
  await slider.press('Enter')
  await dialog.getByText(/Partial data/).waitFor()
  assert.deepEqual(await dialog.locator('li .name').allTextContents(), [odd, release])
  assert.deepEqual(await dialog.locator('.pill').allTextContents(), ['Queue full · 3', 'ID limit reached · 2'])
  assert.equal(await dialog.locator('orders').count(), 0)
  assert.equal(await dialog.evaluate(d => d.scrollWidth), await dialog.evaluate(d => d.clientWidth))
  assert.equal(await dialog.locator('.intake-tip').count(), 2)
  await page.keyboard.press('Escape')
  await dialog.waitFor({state: 'hidden'})
  assert.equal(await page.evaluate(() => document.activeElement.className.includes('cursor')), true)
  const bar = await page.locator('.plot .bar').last().boundingBox()
  await page.touchscreen.tap(bar.x + bar.width / 2, bar.y + 2)
  await dialog.getByText('Unavailable or unconfirmed · 1', {exact: true}).waitFor()
  assert.match(await dialog.innerText(), /1 batch · 1 sample/)
  assert.match(await dialog.innerText(), /\.125/)
  const link = new URL(await dialog.getByRole('link', {name: 'Open in Grafana'}).getAttribute('href'))
  assert.equal(link.searchParams.get('var-pipeline'), release)
  assert.equal(link.searchParams.get('to'), String(state.at))
  assert.equal(link.searchParams.get('from'), String(state.at - state.range))
  await dialog.getByRole('button', {name: release}).tap()
  await page.getByRole('heading', {name: 'Batch processing'}).waitFor()
  assert.match(page.url(), /#pipelines\?pipeline=release-candidate&chart=intake$/)
  assert.equal(await picker.inputValue(), 'rejected')
  await page.reload()
  assert.equal(await picker.inputValue(), 'rejected')
  assert(!hits.includes('/api/reports'), 'Intake inspection requires metrics only')
  // A quiet tail and an invalid high count cannot hide the earlier,
  // partially observed interval or create a new issue.
  state.points.at(-1).rejected = 0
  state.points.push({...state.points.at(-1), rejected: 200, gap: true})
  state.intake.pop()
  state.summary.unavailable = 0
  await page.goto(origin + '/#overview?chart=intake')
  await latest.tap()
  await dialog.getByText(/Partial data/).waitFor()
  assert.deepEqual(await dialog.locator('.pill').allTextContents(), ['Queue full · 3', 'ID limit reached · 2'])
  await noOverflow(page, 'latest intake issue')
  await page.context().close()
}

async function checkReportInterval(browser, origin, problems, demo) {
  const end = Math.floor(demo.at / 30000) * 30000
  const state = quietState(demo)
  state.at = end + 125
  state.log.enabled = true
  state.grafana = 'https://grafana.example.invalid/d/nomarch?var-job=test'
  state.summary.incomplete = 3
  state.points = [
    [-90000, 0], [-60000, 7, true], [-30000, 0], [-15000, 0, true], [0, 2], [125, 1],
  ].map(([offset, incomplete, gap]) =>
    ({at: end + offset, rate: 0, completeRate: 0, rejected: 0, incomplete, gap}))
  const samples = serviceLossFixture(state)
  const reports = [125, 0, -1, -29999, -30000].map((offset, i) => ({
    ...samples[i === 2 ? 2 : 0], at: end + offset, id: '00000000-0000-4000-8000-00000000000' + i,
  }))
  const {page} = await openPage(browser, origin, problems, {width: 320, height: 800},
    {state, reportFixture: reports, touch: true})
  const base = origin + '/#overview?pipeline=' + catalog
  await page.goto(base)
  const picker = page.locator('#chart-metric')
  const slider = page.getByRole('slider')
  const rows = page.locator('.report-table code')
  const clear = page.locator('#clear-time')
  await picker.selectOption('incomplete')
  await slider.press('Home')
  await slider.press('Enter')
  await slider.press('ArrowRight')
  await slider.press('Enter')
  assert.equal(page.url(), base + '&chart=incomplete')
  await slider.press('End')
  await slider.press('ArrowLeft')
  assert.match(await slider.getAttribute('aria-valuetext'), /Partial data/)
  await slider.press('Enter')
  await clear.waitFor()
  assert.equal(page.url(), origin + '/#reports?pipeline=' + catalog + '&after=' + (end - 30000) + '&through=' + end)
  assert.deepEqual(await rows.allTextContents(), [reports[1].id, reports[3].id])
  await page.getByRole('button', {name: 'published in ' + catalog + ', 2 reports', exact: true}).tap()
  await page.locator('#query').fill(reports[3].id)
  assert.deepEqual(await rows.allTextContents(), [reports[3].id])
  assert(!page.url().includes(reports[3].id))
  await noOverflow(page, 'pinned loss reports')
  await clear.tap()
  await page.locator('#clear-service').waitFor()
  assert.equal(await page.locator('#query').inputValue(), reports[3].id)
  assert(!page.url().includes('after='))
  await page.goBack()
  await clear.waitFor()
  await page.goBack()
  await picker.waitFor()
  assert.equal(await picker.inputValue(), 'incomplete')
  const edge = await page.locator('.plot .bar').last().boundingBox()
  await page.touchscreen.tap(edge.x + edge.width / 2, edge.y + 5)
  await clear.waitFor()
  assert.match(page.url(), new RegExp('after=' + end + '&through=' + (end + 125) + '$'))
  assert.deepEqual(await rows.allTextContents(), [reports[0].id])
  assert.match(await page.locator('.interval-filter').innerText(), /\.125/)
  state.at += state.range + 1000
  await page.reload()
  await clear.waitFor()
  assert.deepEqual(await rows.allTextContents(), [reports[0].id], 'Pinned timestamps must not follow the clock')
  const link = new URL(await page.locator('#grafana').getAttribute('href'))
  assert.equal(link.searchParams.get('to'), String(end + 125 + state.range / 2))
  assert.equal(link.searchParams.get('from'), String(end + 125 - state.range / 2))
  assert.equal(link.searchParams.get('var-job'), 'test')
  await page.locator('#pipeline').selectOption(release)
  await page.getByText('No retained reports in this interval', {exact: true}).waitFor()
  assert.match(page.url(), new RegExp('after=' + end + '&through=' + (end + 125) + '$'))
  await page.getByRole('button', {name: '15m', exact: true}).tap()
  await page.getByText('No matching log entries', {exact: true}).waitFor()
  assert(!page.url().includes('after='))
  await page.context().close()
}

async function checkLookup(browser, origin, problems) {
  const {page, hits} = await openPage(browser, origin, problems, {width: 320, height: 800}, {touch: true})
  const requests = []
  page.on('request', request => {
    if (request.url().includes('/api/lookup')) requests.push([request.url(), request.headers()['x-nomarch-event']])
  })
  const location = origin + '/#reports?pipeline=k8s-rollout'
  await page.goto(location)
  const first = page.locator('.report-table .row-link').first()
  const id = await first.textContent()
  await first.tap()
  assert(!hits.includes('/api/lookup'))
  await page.locator('#lookup-report').tap()
  const dialog = page.getByRole('dialog', {name: 'UUID lookup'})
  const stages = dialog.locator('.lookup-list')
  await stages.waitFor()
  assert.deepEqual(await stages.locator('li strong').allTextContents(), ['github-checks', 'release-candidate', 'k8s-rollout'])
  assert.deepEqual(await stages.locator('.lookup-head .pill').allTextContents(), ['Completed', 'Completed', 'Incomplete'])
  assert.match(await stages.innerText(), /route-verified/)
  const input = dialog.getByRole('textbox', {name: 'Event UUID'})
  assert.equal(await input.inputValue(), id)
  await stages.locator('summary').last().tap()
  assert.equal(await stages.locator('details[open] code').innerText(), await page.locator('#detailBody .mask').innerText())
  assert(await dialog.evaluate(d => d.scrollWidth <= d.clientWidth))
  assert(await input.evaluate(field => field.scrollWidth <= field.clientWidth && field.scrollHeight <= field.clientHeight + 1))
  await dialog.press('Escape')
  assert(await page.locator('#detail').isVisible())
  await page.locator('#detail').press('Escape')
  await page.locator('#lookup-open').tap()
  assert.equal(await input.inputValue(), '')
  await input.fill('python-passed')
  await input.press('Enter')
  assert.equal(await input.getAttribute('aria-invalid'), 'true')
  assert.deepEqual(requests, [[origin + '/api/lookup', id]])
  const other = '12345678-abcd-4123-8000-000000000000'
  await input.fill('  ' + other.toUpperCase() + '  ')
  await input.press('Enter')
  await dialog.getByText('No matching reports').waitFor()
  assert.equal(await input.inputValue(), other)
  assert.deepEqual(requests[1], [origin + '/api/lookup', other])
  assert.equal(page.url(), location)
  await input.fill(id)
  await dialog.getByRole('button', {name: 'Look up', exact: true}).tap()
  await stages.waitFor()
  await input.fill('')
  assert(!await stages.count(), 'Editing the UUID kept the previous result')
  await page.evaluate(() => { location.hash = 'overview' })
  await dialog.waitFor({state: 'hidden'})
  await page.locator('#lookup-id').waitFor({state: 'detached'})
  assert.equal(await page.locator('#lookup-body').innerText(), '')
  await page.context().close()
}

async function checkTwoLogs(browser, origin, problems, demo) {
  const state = {...demo, comparison: {enabled: true, count: 3, partial: true}}
  const reportFixture = serviceLossFixture(demo)
  const mask = '0b' + '1'.padStart(32, '0')
  reportFixture[0].match = {primary: 1, other: 1, mask, at: demo.at - 4000,
    missing: ['<second-log>', 'queue & "mail"']}
  reportFixture[2].match = {primary: 2, other: 2}
  reportFixture[3] = {...reportFixture[2]}
  const {page} = await openPage(browser, origin, problems, {width: 320, height: 840},
    {state, reportFixture, touch: true})
  await page.goto(origin + '/#reports')
  const matched = page.locator('#show-matches')
  const rows = page.locator('.report-table tbody tr')
  await page.getByText(/second log has limited history/).waitFor()
  assert.equal(await rows.count(), 4)
  assert.equal(await rows.evaluateAll(list => new Set(list.map(row => row.querySelector('button').id)).size), 4)
  await matched.tap()
  assert.equal(await rows.count(), 3)
  assert.equal(await page.locator('.report-table .pill').count(), 3)
  assert.equal(await page.locator('.rank-options .muted').innerText(), '3 retained reports')
  await noOverflow(page, 'matched UUIDs')
  await rows.first().getByRole('button').tap()
  const other = page.locator('.other-log')
  assert.equal(await other.locator('.mask').innerText(), mask)
  assert.deepEqual(await other.locator('.pill').allTextContents(), ['<second-log>', 'queue & "mail"'])
  assert.equal(await page.locator('second-log').count(), 0)
  await page.locator('#close').tap()
  await rows.last().getByRole('button').tap()
  await page.getByText(/before pairing attempts/).waitFor()
  assert.equal(await other.locator('.mask').count(), 0)
  await page.locator('#close').tap()

  // A broken comparison must never remove the primary reports.
  state.comparison.problem = 'Cannot read the configured report file.'
  for (const report of reportFixture) delete report.match
  await page.locator('#refresh').tap()
  await page.getByText('Comparison unavailable', {exact: true}).first().waitFor()
  assert.equal(await rows.count(), 0)
  await page.locator('#show-primary').tap()
  assert.equal(await rows.count(), 4)
  await rows.first().getByRole('button').tap()
  assert.equal(await other.count(), 0)
  await page.context().close()
}

async function checkReordering(page, fixture) {
  const rows = page.locator('table.pipelines .row-link')
  const last = rows.last()
  const name = await last.innerText()
  await last.focus()
  fixture.pipelines.find(p => p.name === name).incomplete = 1
  fixture.summary.incomplete = 1
  fixture.lifetime.incomplete = 1
  await page.evaluate(() => document.getElementById('refresh').click())
  await rows.first().filter({hasText: name}).waitFor()
  assert.equal(await page.evaluate(() => document.activeElement.innerText), name)
}

async function checkLowTraffic(page, fixture) {
  const checkin = {added: 1, completed: 1, rate: 1/900, completeRate: 1/900}
  Object.assign(fixture.summary, checkin)
  Object.assign(fixture.pipelines[0], checkin)
  await page.getByRole('button', {name: 'Refresh dashboard'}).click()
  await page.locator('.quiet').waitFor({state: 'hidden'})
  assert.equal(await page.locator('.metric-value').first().textContent(), '4/h')
  assert.equal(await page.locator('.metric-detail').nth(1).innerText(), '4 IDs/h')
  const cell = page.locator('table.pipelines td').filter({hasText: '<0.01'})
  assert.equal(await cell.innerText(), '<0.01')
}

function grafanaMetrics(pipeline) {
  const label = 'pipeline=' + JSON.stringify(pipeline)
  const counters = ['added', 'updated', 'completed', 'expired', 'incomplete', 'suppressed']
    .map(name => 'nomarch_events_' + name + '_total')
    .concat('nomarch_queue_full_total', 'nomarch_limit_rejected_total', 'nomarch_unavailable_total')
  const gauges = ['nomarch_tracked_events', 'nomarch_queued_batches']
  const batch = 'nomarch_batch_processing_seconds'
  return [
    ...counters.map(name => `# TYPE ${name} counter\n${name}{${label}} 0`),
    ...gauges.map(name => `# TYPE ${name} gauge\n${name}{${label}} 0`),
    '# TYPE ' + batch + ' histogram',
    `${batch}_bucket{${label},le="0.001"} 0`,
    `${batch}_bucket{${label},le="+Inf"} 0`,
    `${batch}_count{${label}} 0`,
    `${batch}_sum{${label}} 0`,
    '',
  ].join('\n')
}

async function assertGrafanaLink(link, destination, fixed, view, pipeline) {
  await link.waitFor()
  const target = new URL(await link.getAttribute('href'))
  assert.equal(target.origin + target.pathname, destination.origin + destination.pathname)
  assert.equal(target.hash, '')
  assert.equal([...target.searchParams].length, 6)
  assert.deepEqual(Object.fromEntries(target.searchParams), {...fixed,
    'var-pipeline': pipeline, from: String(view.at - view.range), to: String(view.at),
  })
  assert.equal(await link.getAttribute('target'), '_blank')
  assert.deepEqual(new Set((await link.getAttribute('rel')).split(/\s+/)), new Set(['noopener', 'noreferrer']))
}

async function checkGrafana(browser, binary, work, problems) {
  const pipeline = 'intake / café & x?+λ'
  const missing = 'synthetic-query-approval'
  const event = '00000000-0000-4000-8000-000000000042'
  const mock = createServer((req, res) => {
    if (req.method === 'GET' && req.url === '/') return res.end('{"status":"pass","service_id":"nomarch","version":"test"}')
    if (req.method === 'GET' && req.url === '/metrics') return res.end(grafanaMetrics(pipeline))
    problems.push('Unexpected upstream or Grafana request: ' + req.method + ' ' + req.url)
    res.writeHead(404).end()
  })
  let app, page
  try {
    mock.listen(0, '127.0.0.1')
    await once(mock, 'listening')
    const source = 'http://127.0.0.1:' + mock.address().port
    const destination = new URL(source + '/grafana/d/nomarch/check-ins')
    const fixed = {orgId: '7', 'var-job': 'nomarch sample+job', 'var-instance': '127.0.0.1:8181'}
    destination.search = new URLSearchParams({...fixed, from: 'now-90d', to: 'now',
      'var-pipeline': 'old pipeline', search: missing, event})
    const log = join(work, 'grafana-reports.log')
    const at = new Date(Date.now() - 1500).toISOString()
    writeFileSync(log, `[${at} INFO  nomarch::processor] event id ${event} did not complete pipeline "${pipeline}" : 0b${'0'.repeat(31)}1 missing ["${missing}"]\n`)
    app = spawn(binary, ['-listen', '127.0.0.1:0', '-interval', '2s', '-nomarch', source,
      '-reports', log, '-grafana', destination.href], {cwd: work, stdio: ['ignore', 'ignore', 'pipe']})
    const origin = await listening(app)
    const opened = await openPage(browser, origin, problems, {width: 320, height: 760}, {touch: true})
    page = opened.page
    await page.goto(origin)
    const header = page.getByRole('link', {name: 'Grafana', exact: true})
    await header.waitFor()
    await page.getByRole('button', {name: 'Pause automatic updates'}).tap()
    const range = page.getByRole('button', {name: '5m', exact: true})
    const overview = await loadState(page, '5m', '', () => range.tap())
    assert.equal(overview.range, 300000)
    await assertGrafanaLink(header, destination, fixed, overview, '$__all')
    await noOverflow(page, '320 px Grafana header')

    const reports = await loadState(page, '5m', '', () => page.getByRole('link', {name: 'Loss reports'}).tap())
    await page.getByRole('searchbox').fill(missing)
    await page.getByRole('button', {name: event}).tap()
    const dialog = page.getByRole('dialog', {name: 'Loss report'})
    await assertGrafanaLink(dialog.getByRole('link', {name: 'Open in Grafana'}),
      destination, fixed, reports, pipeline)
    await noOverflow(page, '320 px Grafana detail')
    await dialog.getByRole('button', {name: 'Close'}).tap()

    const filter = page.getByRole('combobox', {name: 'Filter by pipeline'})
    const filtered = await loadState(page, '5m', pipeline, () => filter.selectOption(pipeline))
    await assertGrafanaLink(header, destination, fixed, filtered, pipeline)
  } finally {
    try { await page?.context().close() } finally {
      try { await stop(app) } finally { await new Promise(done => mock.close(done)) }
    }
  }
}

async function checkExamples(browser, origin, problems) {
  const cases = [
    ['tenant-onboarding', ['owner-access']],
    ['saas-export', ['downloadable', 'stored,downloadable']],
    ['webhook-delivery', ['effect-committed']],
    ['catalog-change', ['search-visible', 'cache-invalidated']],
    ['github-checks', ['python-passed', 'rust-passed', 'rust-passed,python-passed']],
    ['release-candidate', ['smoke-passed', 'published,smoke-passed']],
    ['k8s-rollout', ['route-verified', 'rollout-ready,route-verified']],
    ['scheduled-backup', ['restore-verified', 'job-complete,restore-verified']],
  ]
  for (const mobile of [false, true]) {
    const viewport = mobile ? {width: 320, height: 760} : {width: 1440, height: 960}
    const {page, hits} = await openPage(browser, origin, problems, viewport, {touch: mobile})
    const start = origin + '/#reports?pipeline=k8s-rollout&range=5m'
    const [records] = await Promise.all([
      page.waitForResponse(res => new URL(res.url()).pathname === '/api/reports'),
      page.goto(start),
    ])
    const reports = await records.json()
    await page.locator('#mode').waitFor()
    await page.locator('#pause').click()
    await page.getByRole('searchbox').fill('route-verified')
    assert(!hits.includes('/examples.js') && !hits.includes('/examples.css'))
    if (mobile) await page.locator('#theme').tap()
    const picker = page.locator('#examples[open]')
    await page.locator('#mode').press('Enter')
    await picker.locator('.example-sample h3').waitFor()
    assert.equal(await picker.locator('.example-id code').innerText(), 'k8s-rollout')
    const startBounds = await picker.boundingBox()
    const menu = picker.locator('.example-menu button')
    assert.equal(await menu.count(), cases.length)
    const initialButtons = await menu.evaluateAll(nodes => nodes.map(n => n.getBoundingClientRect().y))
    for (const [i, [pipeline, variants]] of cases.entries()) {
      if (mobile) await picker.locator('select').selectOption(pipeline)
      else await menu.nth(i).press('Enter')
      const options = picker.locator('.example-option')
      assert.equal(await options.count(), variants.length === 1 ? 0 : variants.length)
      for (const [j, missing] of variants.entries()) {
        if (variants.length > 1) {
          if (mobile) await options.nth(j).tap()
          else await options.nth(j).press('Enter')
          assert.equal(await options.nth(j).getAttribute('aria-pressed'), 'true')
        }
        const row = reports.find(r => r.pipeline === pipeline && r.missing.join(',') === missing)
        assert(row, 'No generated example for ' + pipeline + ' ' + missing)
        assert.equal(await picker.locator('.example-id code').innerText(), pipeline)
        assert.deepEqual(await picker.locator('.absent code').allTextContents(), row.missing)
        const statuses = await picker.locator('.example-checks .pill').allTextContents()
        statuses.forEach((text, bit) => assert.equal(text === 'Seen', row.mask.at(-bit - 1) === '1'))
        assert(await picker.locator('.example-next p').innerText())
        assert.equal(await picker.locator('footer code').textContent(), row.id.slice(0, 8) + '…')
        assert.equal(await picker.evaluate(el => [...el.querySelectorAll('#examples-body, .example-layout')]
          .every(n => n.scrollWidth <= n.clientWidth + 1)), true)
        assert.deepEqual(await picker.boundingBox(), startBounds)
        if (!mobile) assert.deepEqual(await menu.evaluateAll(nodes => nodes.map(n => n.getBoundingClientRect().y)), initialButtons)
        const open = picker.locator('#example-report')
        if (mobile) {
          const targets = picker.locator('button:visible, select:visible')
          assert.equal(await targets.evaluateAll(buttons => buttons.every(b => {
            const {width, height} = b.getBoundingClientRect()
            return width >= 44 && height >= 44
          })), true, 'Small touch target in ' + pipeline)
        }
        if (mobile) await open.tap()
        else await open.press('Enter')
        const detail = page.locator('#detail[open]')
        assert.equal(await detail.locator('#eventID').textContent(), row.id)
        assert.equal(await detail.locator('.mask').textContent(), row.mask)
        if (pipeline === 'k8s-rollout' && j === 0) {
          await detail.locator('#map-report').click()
          assert.equal(await page.locator('#service-map[open] code').textContent(), row.id)
          await page.keyboard.press('Escape')
          await detail.locator('#lookup-report').click()
          await page.locator('#lookup[open] .lookup-list').waitFor()
          assert.equal(await page.locator('#lookup-id').inputValue(), row.id)
          assert.equal(await page.locator('.lookup-list li').count(), 3)
          await page.keyboard.press('Escape')
        }
        await page.keyboard.press('Escape')
        assert.equal(await page.evaluate(() => document.activeElement.id), 'example-report')
        assert.equal(page.url(), start)
      }
    }
    await page.keyboard.press('Escape')
    assert.equal(await page.evaluate(() => document.activeElement.id), 'mode')
    assert.equal(await page.getByRole('searchbox').inputValue(), 'route-verified')
    assert.equal(hits.filter(h => h === '/api/reports').length, 1)
    assert.equal(hits.filter(h => h === '/examples.js').length, 1)
    assert.equal(hits.filter(h => h === '/examples.css').length, 1)
    await noOverflow(page, 'examples')
    await page.context().close()
  }

  // Connection has no cached reports. A direct visit must still support the tour.
  const {page, hits} = await openPage(browser, origin, problems, {width: 1024, height: 840})
  await page.goto(origin + '/#connection')
  await page.locator('#mode').waitFor()
  assert(!hits.includes('/api/reports'))
  await page.locator('#mode').click()
  await page.locator('#example-report').click()
  assert.equal(hits.filter(p => p === '/api/reports').length, 1)
  await page.getByRole('button', {name: 'Inspect pipeline', exact: true}).click()
  await page.waitForURL(origin + '/#pipelines?pipeline=tenant-onboarding')
  await page.locator('#examples').waitFor({state: 'hidden'})
  assert.equal(await page.locator('dialog[open]').count(), 0)
  await page.context().close()

  const mismatch = await openPage(browser, origin, problems, {width: 1024, height: 840}, {reportFixture: [{
    pipeline: 'tenant-onboarding', mask: '0b' + '0'.repeat(30) + '11',
    id: '00000000-0000-4000-a084-000000000001', missing: ['owner-access'], at: Date.now(),
  }]})
  await mismatch.page.goto(origin)
  await mismatch.page.locator('#mode').click()
  await mismatch.page.getByText('No matching demo report', {exact: true}).waitFor()
  assert.equal(await mismatch.page.locator('#example-report').count(), 0)
  await mismatch.page.context().close()

  // Another process can serve this address while the tab is in the background.
  const {page: switched} = await openPage(browser, origin, problems, {width: 1024, height: 840})
  const demo = await loadState(switched, '15m', '', () => switched.goto(origin))
  await switched.locator('#mode').click()
  await switched.locator('#example-report').click()
  await switched.locator('#detail[open]').waitFor()
  await switched.route(/\/api\/state\?/, route => route.fulfill({
    json: {...demo, demo: false, log: {enabled: false, partial: false, count: 0}},
  }))
  await switched.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
  await switched.locator('#mode').waitFor({state: 'hidden'})
  assert.equal(await switched.locator('dialog[open]').count(), 0)
  await switched.context().close()
}

async function main() {
  const work = mkdtempSync(join(tmpdir(), 'nomarch-ui-browser-'))
  let server, browser
  try {
    const binary = join(work, 'nomarch-ui')
    execFileSync('go', ['build', '-o', binary, '.'], {
      cwd: resolve(__dirname, '..'), stdio: 'inherit', timeout: 120000,
      env: {...process.env, GOPROXY: 'off', GOSUMDB: 'off', GOTOOLCHAIN: 'local'},
    })
    server = spawn(binary, ['-demo', '-listen', '127.0.0.1:0', '-interval', '2s'], {
      cwd: work, stdio: ['ignore', 'ignore', 'pipe'],
    })
    const origin = await listening(server)
    browser = await chromium.launch({headless: true})
    const problems = []
    await checkExamples(browser, origin, problems)
    console.log('All 15 demo examples, exact reports, maps, lookup, filters, focus and mobile navigation passed')
    const {page} = await openPage(browser, origin, problems, {width: 1440, height: 1000})
    const demo = await loadState(page, '15m', '', () => page.goto(origin))
    assert.equal(demo.demo, true)
    await page.locator('.recent-row').first().waitFor()
    assert.equal(await page.locator('#grafana').getAttribute('href'), null)
    assert.equal(await page.locator('#grafana').isVisible(), false)
    await noOverflow(page, 'desktop overview')
    await checkLiveCursor(page)

    await page.getByRole('button', {name: 'Pause automatic updates'}).click()
    await page.getByText(/Automatic updates are paused/).waitFor()
    await assert.rejects(page.waitForRequest(r => isState(r, '15m'), {timeout: demo.interval + 300}),
      {name: 'TimeoutError'})
    for (const section of ['pipelines', 'connection', 'reports', 'overview']) {
      const state = await loadState(page, '15m', '', () => page.locator('nav a[href^="#' + section + '"]').click())
      assert.equal(state.pipelines.length, demo.pipelines.length)
      if (section === 'overview') {
        assert.ok(state.points.length && state.batchBars.length)
      } else {
        assert.deepEqual(state.points, [])
        for (const field of ['intake', 'batchBars']) assert.equal(field in state, false)
        if (section === 'connection') {
          assert.equal(state.barPeriod, 30000)
          assert.ok(state.processBars.length >= 30 && state.processBars.length <= 31)
          await page.getByRole('slider', {name: /average CPU usage/}).waitFor()
          await page.getByRole('slider', {name: /resident memory/}).waitFor()
        } else assert.equal('barPeriod' in state, false)
      }
      assert.equal('processBars' in state, section === 'connection')
      assert.equal('timings' in state, section === 'pipelines')
    }
    const chart = page.getByRole('slider')
    await chart.focus()
    await chart.press('Home')
    assert.equal(await chart.getAttribute('aria-valuenow'), '1')
    await chart.press('ArrowRight')
    assert.equal(await chart.getAttribute('aria-valuenow'), '2')
    await page.locator('.tooltip').waitFor()
    await chart.press('End')
    assert.equal(await chart.getAttribute('aria-valuenow'), await chart.getAttribute('aria-valuemax'))
    await chart.press('Escape')
    await page.locator('.tooltip').waitFor({state: 'hidden'})

    const range = page.getByRole('button', {name: '5m', exact: true})
    assert.equal((await loadState(page, '5m', '', () => range.click())).range, 300000)
    assert.equal(await range.getAttribute('aria-pressed'), 'true')
    const pipeline = await inspectFromSearch(page, 'desktop')
    const filter = page.getByRole('combobox', {name: 'Filter by pipeline'})
    const filtered = await loadState(page, '5m', pipeline, () => filter.selectOption(pipeline))
    assert.equal(filtered.selected, pipeline)
    assert.deepEqual(filtered.points, [])
    await loadState(page, '5m', pipeline, () => page.getByRole('link', {name: 'Overview'}).click())
    const rows = page.locator('table.pipelines tbody tr')
    await rows.first().waitFor()
    assert.equal(await rows.count(), 1)
    assert.equal(await rows.first().getByRole('rowheader').innerText(), pipeline)
    const details = await loadState(page, '5m', pipeline, () => rows.first().getByRole('button').click())
    assert.ok(details.points.length)
    const latest = await loadState(page, '5m', pipeline, () => page.locator('#batch-history').click())
    await page.locator('.plot .bar').first().waitFor()
    assert.equal(await page.locator('#chart-metric').inputValue(), 'batches')
    assert.equal(new URLSearchParams(page.url().split('?')[1]).get('pipeline'), pipeline)
    assert.equal(latest.batchBars.reduce((sum, row) => sum + row.batches, 0), latest.summary.batches)
    assert.equal(latest.batchBars.reduce((sum, row) => sum + row.checkins, 0), latest.summary.added + latest.summary.updated)
    await loadState(page, '5m', pipeline, () => page.getByRole('button', {name: 'Resume automatic updates'}).click())
    await page.waitForResponse(r => isState(r, '5m', pipeline))
    await page.context().close()
    console.log('Desktop filters, search, chart focus across refresh and pause/resume passed')

    const serviceLosses = serviceLossFixture(demo)
    const {page: mobile} = await openPage(browser, origin, problems, {width: 390, height: 844},
      {reportFixture: serviceLosses, touch: true})
    await mobile.goto(origin)
    await mobile.locator('.recent-row').first().waitFor()
    await noOverflow(mobile, 'mobile overview')
    await inspectFromSearch(mobile, 'mobile')
    await checkServiceLossReports(mobile, serviceLosses)
    await mobile.context().close()
    await checkBatches(browser, origin, problems, demo)
    console.log('Batch lifetime and interval means, sparse rates, idle rows, mobile sorting and deep links passed')
    await checkTimings(browser, origin, problems, demo)
    console.log('Batch time bands, threshold counts, idle intervals, keyboard and touch passed')
    await checkReportVersions(browser, origin, problems, demo)
    console.log('Report reuse, rolling expiration, restart, concurrent update and retry passed')
    await checkCombinations(browser, origin, problems, demo)
    await checkActivityBars(browser, origin, problems, demo)
    await checkBatchTouch(browser, origin, problems, demo)
    await checkCapacityTable(browser, origin, problems, demo)
    console.log('Compared live and file limits, empty slots, percent precision, pause, sorting and saved links')
    await checkServerCapacity(browser, origin, problems, demo)
    console.log('Server, file and mixed capacity sources, uncapped pipelines and calculator refresh passed')
    await checkLogging(browser, origin, problems, demo)
    console.log('Server and file logging settings, unconfirmed flags, refresh and lookup hints passed')
    await checkProcessHistory(browser, origin, problems, demo)
    console.log('Process averages, sampled memory, missing readings, chart focus, resize and touch passed')
    await checkTotals(browser, origin, problems, demo)
    console.log('Range and startup counts, gap warnings, unavailable intervals and mobile keyboard access passed')
    await checkSampleGaps(browser, origin, problems, demo)
    await checkIntake(browser, origin, problems, demo)
    await checkReportInterval(browser, origin, problems, demo)
    await checkTwoLogs(browser, origin, problems, demo)
    await checkLookup(browser, origin, problems)
    await checkMapEdges(browser, origin, problems, demo)
    console.log('Mobile reports, intake causes, chart links, two-log matching, UUID lookup, combinations, capacity, service maps and configuration mismatch passed')

    const fixture = quietState(demo)
    const {page: quiet, hits} = await openPage(browser, origin, problems, {width: 1440, height: 1000}, {state: fixture})
    await quiet.goto(origin)
    await quiet.getByText('No check-ins', {exact: true}).waitFor()
    await quiet.getByRole('heading', {name: 'Since Nomarch started'}).waitFor()
    assert.equal(await quiet.locator('#grafana').getAttribute('href'), null)
    assert.equal(await quiet.locator('#grafana').isVisible(), false)
    assert.equal(await quiet.locator('#mode').isVisible(), false)
    assert(!hits.includes('/examples.css') && !hits.includes('/examples.js'))
    assert.equal(await quiet.locator('.totals dd').first().innerText(), '137')
    await quiet.locator('#chart-metric').selectOption('batches')
    await quiet.getByText('No processed batches', {exact: true}).waitFor()
    assert.equal(await quiet.locator('.bar,.zero').count(), 0)
    await quiet.locator('#chart-metric').selectOption('throughput')
    await checkReordering(quiet, fixture)
    await checkLowTraffic(quiet, fixture)
    await quiet.getByRole('link', {name: 'Loss reports'}).click()
    await quiet.getByText('Individual reports are off', {exact: true}).waitFor()
    assert(!hits.includes('/api/reports'), 'Metrics-only page requested individual reports')
    assert(!await quiet.locator('#lookup-open').count())
    assert(!hits.includes('/api/lookup'))
    await quiet.context().close()
    console.log('Quiet chart, startup totals, row focus and disabled reports passed')

    await checkGrafana(browser, binary, work, problems)
    assert.deepEqual(problems, [])
    console.log('Grafana links preserve ranges, selectors and privacy at 320 px without contacting Grafana')
  } finally {
    try { await browser?.close() } finally {
      try { await stop(server) } finally { rmSync(work, {recursive: true, force: true}) }
    }
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })

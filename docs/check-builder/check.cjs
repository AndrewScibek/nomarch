'use strict'

// Optional offline browser check. --live compares the predictions with real reports.
const assert = require('node:assert/strict')
const {execFileSync} = require('node:child_process')
const {mkdtempSync, readFileSync, rmSync} = require('node:fs')
const {tmpdir} = require('node:os')
const {join, resolve} = require('node:path')
const {pathToFileURL} = require('node:url')
const {chromium} = require('playwright-core')

const root = resolve(process.env.NOMARCH_SOURCE || join(__dirname, '../..'))
const live = process.argv.includes('--live')
const url = pathToFileURL(join(__dirname, 'index.html')).href
const expected = new Map()
for (const file of ['use-cases/config', 'use-cases/incidents', 'announcements/config', 'bike-map/config']) {
  const config = JSON.parse(readFileSync(join(root, 'examples', file + '.json'), 'utf8'))
  for (const pipeline of config.pipelines) expected.set(pipeline.name, pipeline)
}

async function exported(page, directory) {
  const pending = page.waitForEvent('download')
  await page.click('#download')
  const download = await pending
  const file = join(directory, 'input.json')
  await download.saveAs(file)
  const json = readFileSync(file, 'utf8')
  assert.equal(json, await page.textContent('#json'))
  const [pipeline] = JSON.parse(json).pipelines
  const filename = 'nomarch-' + pipeline.name + '.json'
  assert.equal(download.suggestedFilename(), filename)
  const command = (await page.textContent('#cmd')).split(' ')
  assert.deepEqual(command.slice(0, 4), ['python3', '-B', 'examples/use-cases/try_checks.py', filename])
  if (live) {
    // Always invoke the checked-in script directly, without a shell.
    const options = command.slice(4)
    assert.ok(options.every(word => ['--skip', '--repeat'].includes(word) ||
      pipeline.services.some(service => service.name === word)))
    const runner = join(root, 'examples/use-cases/try_checks.py')
    const output = execFileSync('python3', ['-B', runner, file, ...options], {encoding:'utf8', timeout:25000})
    const prediction = await page.textContent('#log')
    const line = output.trim().split('\n').at(-1)
    assert.equal(line.replace(/^event id [0-9a-f-]{36} /, 'event id <uuid> '),
      prediction || 'No report. No check-in started the timer.')
    assert.equal(readFileSync(file, 'utf8'), json)
  }
  return pipeline
}

async function verify(browser, directory, mobile) {
  const page = await browser.newPage({
    viewport: mobile ? {width: 320, height: 720} : {width: 1366, height: 900},
    colorScheme: mobile ? 'dark' : 'light', serviceWorkers: 'block',
  })
  page.setDefaultTimeout(7000)
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  await page.route('**/*', route => {
    if (route.request().url() === url) return route.continue()
    errors.push(route.request().url())
    return route.abort()
  })
  await page.goto(url)
  const names = await page.locator('#preset option').evaluateAll(options => options.map(o => o.value))
  assert.equal(new Set(names).size, 16)
  for (const name of names) {
    await page.selectOption('#preset', name)
    const original = expected.get(name)
    assert.ok(original)
    assert.equal(await page.locator('.digit').count(), original.services.length)
    if (!mobile) assert.deepEqual(await exported(page, directory), original)
    for (const [i, service] of original.services.entries()) {
      const bit = page.locator('.digit').nth(original.services.length - i - 1)
      await bit.click()
      assert.equal(await bit.getAttribute('aria-pressed'), 'true')
      assert.equal(await page.inputValue('.entry[data-picked] .name'), service.name)
      assert.ok((await page.textContent('#picked')).includes(service.name))
      assert.ok((await page.textContent('#evidence')).length > 15)
    }
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  }
  await page.selectOption('#preset', 'tenant-onboarding')
  await page.click('#once')
  assert.match(await page.textContent('#log'), /0111$/)
  await page.locator('.digit').first().click()
  assert.match(await page.textContent('#picked'), /After completion/)
  const fields = page.locator('.entry .name')
  await fields.nth(1).fill('workspace-created')
  assert.ok(await page.isDisabled('#download'))
  assert.equal(await page.textContent('#cmd'), '')
  await fields.nth(1).fill('storage-ready')
  assert.ok(!await page.isDisabled('#download'))
  await page.selectOption('#preset', 'github-checks')
  await page.selectOption('#preset', 'tenant-onboarding')
  assert.equal(await fields.nth(1).inputValue(), 'storage-ready')
  assert.ok(JSON.parse(await page.textContent('#json')).pipelines[0].services[0].children.includes('storage-ready'))
  for (const checkbox of await page.locator('.must input').all()) await checkbox.uncheck()
  assert.match(await page.textContent('#log'), /0001$/)
  for (const select of await page.locator('.entry select').all()) await select.selectOption('0')
  assert.equal(await page.textContent('#status'), 'No report')
  if (!mobile) await exported(page, directory)
  await page.click('#reset')
  await page.click('#once')
  for (let i = 4; i < 32; i++) await page.click('#add')
  assert.ok(await page.isDisabled('#add'))
  assert.match(await page.textContent('#log'), /1{32}$/)
  if (!mobile) await exported(page, directory)
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  assert.deepEqual(errors, [])
  await page.close()
  console.log((mobile ? 'Mobile' : 'Desktop') + ' verified all presets and service bits.')
}

async function main() {
  const directory = mkdtempSync(join(tmpdir(), 'nomarch-check-builder-'))
  let browser
  try {
    browser = await chromium.launch({headless:true})
    await verify(browser, directory, false)
    await verify(browser, directory, true)
  } finally {
    await browser?.close()
    rmSync(directory, {recursive:true, force:true})
  }
}

main().catch(error => {console.error(error); process.exitCode = 1})

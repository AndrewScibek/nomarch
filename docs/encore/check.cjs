'use strict'

// Run offline with Node.js, playwright-core, Chromium and Python 3.9+.
const assert = require('node:assert/strict')
const {execFileSync} = require('node:child_process')
const {resolve, join} = require('node:path')
const {pathToFileURL} = require('node:url')
const {chromium} = require('playwright-core')

const url = pathToFileURL(join(__dirname, 'index.html')).href
const root = resolve(process.env.NOMARCH_SOURCE || join(__dirname, '../..'))

function reference() {
  return JSON.parse(execFileSync(process.env.PYTHON || 'python3', ['-B', '-c', `
from audit import audit, HERE
import json
path = HERE / "show.jsonl"
first = audit(path)
def score(wait):
    data = audit(path, wait)
    def mask(row):
        missing = row["board_missing"]
        return "".join("0" if step in missing else "1" for step in ("counted", "stored", "received"))
    return [data["board"]["Comet"], data["board"]["Firefly"], [mask(row) for row in data["rows"]]]
print(json.dumps({"capture": first, "states": [score(ms) for ms in range(first["end_ms"] - first["close_ms"] + 1)]}))
`], {cwd: join(root, 'examples', 'encore'), encoding: 'utf8'}))
}

async function checkDelays(page, expected) {
  const data = JSON.parse(await page.locator('#capture').textContent())
  const {close_ms, end_ms, rows} = expected.capture
  assert.deepEqual(data, {close_ms, end_ms, rows: rows.map(({number, song, first_ms, counted_lines}) =>
    ({number, song, first_ms, counted_lines}))})
  // Exercise the actual slider and compare each tap, including the exact cutoff.
  const result = await page.evaluate(states => {
    const get = id => document.getElementById(id)
    const input = get('delay')
    const taps = [...document.querySelectorAll('#rows button')]
    function label(bits) {
      return {111: 'Counted', '011': 'Stored', '001': 'Received'}[bits]
    }
    const final = states[states.length - 1][2]
    for (const [wait, [a, b, bits]] of states.entries()) {
      input.value = wait
      input.dispatchEvent(new Event('input'))
      const title = a === b ? 'It’s a tie' : a > b ? 'Comet leads' : 'Firefly leads'
      if (+get('Comet').value !== a || +get('Firefly').value !== b ||
          get('leader').textContent !== title || get('total').textContent !== (a + b) + ' of ' + bits.length ||
          !get('command').textContent.endsWith('--wait-ms ' + wait + ' --keep-open')) return 'score or command at ' + wait
      for (const [i, mask] of bits.entries()) {
        const [board, end] = taps[i].querySelectorAll('.state')
        if (board.textContent !== label(mask) || end.textContent !== label(final[i])) return 'tap ' + (i + 1) + ' at ' + wait
      }
      if (get('left').textContent !== bits[4] || get('right').textContent !== final[4]) return 'detail at ' + wait
    }
    return 'ok'
  }, expected.states)
  assert.equal(result, 'ok')
}

async function main() {
  const expected = reference()
  const browser = await chromium.launch({headless: true})
  const problems = []
  try {
    for (const phone of [false, true]) {
      const context = await browser.newContext({
        viewport: phone ? {width: 320, height: 760} : {width: 1440, height: 950},
        isMobile: phone, hasTouch: phone, colorScheme: phone ? 'dark' : 'light',
        serviceWorkers: 'block', locale: 'en-US',
      })
      await context.route('**/*', route => {
        if (route.request().url() === url) return route.continue()
        problems.push('Unexpected request ' + route.request().url())
        return route.abort()
      })
      const page = await context.newPage()
      page.setDefaultTimeout(4000)
      page.on('pageerror', error => problems.push(error.message))
      page.on('console', msg => { if (msg.type() === 'error') problems.push(msg.text()) })
      await page.goto(url)
      await page.locator('#poll').waitFor()
      const choose = node => phone ? node.tap() : node.press('Enter')
      const slider = page.locator('#delay')
      if (!phone) await checkDelays(page, expected)
      await choose(page.locator('#reset'))
      assert.equal(await slider.inputValue(), '0')
      for (const wait of [0, 1, 31, 251, 2000]) {
        if (wait) await choose(page.locator(wait === 2000 ? '#end' : '#next'))
        assert.equal(await slider.inputValue(), String(wait))
        assert.equal(await page.locator('#next').isDisabled(), wait >= 251)
        if (phone) await page.evaluate(() => window.scrollTo(0, 0))
        for (const [i, mask] of expected.states[wait][2].entries()) {
          const tap = page.locator('#rows button').nth(i)
          await choose(tap)
          assert.equal(await tap.getAttribute('aria-pressed'), 'true')
          assert.equal(await page.locator('#left').textContent(), mask)
          const end = expected.states[2000][2][i]
          assert.equal(await page.locator('#right').textContent(), end)
          const labels = [2, 1, 0].map(bit => mask[bit] === '1' ? 'Included' : end[bit] === '1' ? 'Too late' : 'Unseen')
          assert.deepEqual(await page.locator('.steps small').allTextContents(), labels)
          assert.ok(await tap.evaluate(el => el.getBoundingClientRect().top >= 0))
          assert.ok(await page.locator('#story').evaluate(el => el.getBoundingClientRect().bottom <= innerHeight))
        }
      }
      await slider.press('Home')
      await slider.press('ArrowRight')
      assert.equal(await slider.inputValue(), '1')
      await choose(page.locator('summary'))
      assert.match(await page.locator('#command').innerText(), /replay\.py --wait-ms 1 --keep-open$/)
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
      await context.close()
    }
    assert.deepEqual(problems, [])
    console.log('Verified', expected.states.length, 'delays, every eligible tap, the replay command and desktop and touch navigation.')
  } finally {
    await browser.close()
  }
}

main().catch(error => {
  console.error(error)
  process.exitCode = 1
})

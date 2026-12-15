import { plot, cursorState, countPeriod, latestIntake } from './chart.js'
import { serviceMap } from './map.js'
import { openLookup } from './lookup.js'
import { processingTimes } from './timings.js'

const $ = id => document.getElementById(id)
const titles = {overview: 'Overview', pipelines: 'Pipelines', reports: 'Loss reports', connection: 'Connection'}
const paths = {
  dashboard: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  pipeline: 'M3 3h6v6H3z M15 15h6v6h-6z M9 6h5a4 4 0 0 1 4 4v5 M6 9v5a4 4 0 0 0 4 4h5',
  alert: 'M10.3 4a2 2 0 0 1 3.4 0l8 14a2 2 0 0 1-1.7 3H4a2 2 0 0 1-1.7-3z M12 9v5 M12 17v.1',
  server: 'M3 3h18v7H3z M3 14h18v7H3z M6 6.5h1 M6 17.5h1',
  moon: 'M20.8 14.1A9 9 0 0 1 10 3.2 9 9 0 1 0 20.8 14.1z',
  sun: 'M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0 M12 2v2 M12 20v2 M2 12h2 M20 12h2 M5 5l1.5 1.5 M17.5 17.5 19 19 M5 19l1.5-1.5 M17.5 6.5 19 5',
  pause: 'M7 5h3v14H7z M14 5h3v14h-3z',
  play: 'M6 4l13 8-13 8z',
  refresh: 'M20 5v6h-6 M4 19v-6h6 M20 11a8 8 0 0 0-14-5 M4 13a8 8 0 0 0 14 5',
  down: 'm6 9 6 6 6-6',
  right: 'm9 6 6 6-6 6',
  arrow: 'M4 12h16m-6-6 6 6-6 6',
  external: 'M14 3h7v7 M21 3 10 14 M10 5H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5',
  close: 'm6 6 12 12 M6 18 18 6',
  pulse: 'M2 12h5l3-9 4 18 3-9h5',
  check: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M8 12l3 3 5-6',
  stack: 'M2 7l10-5 10 5-10 5z M2 12l10 5 10-5 M2 17l10 5 10-5',
  timer: 'M20 14a8 8 0 1 1-16 0 8 8 0 0 1 16 0 M12 10v4l3-2 M9 2h6 M12 2v4 M18 8l2-2',
  copy: 'M9 9h11v12H9z M15 9V3H4v12h5',
  find: 'M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0 M15 15l6 6',
  info: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M12 11v5 M12 8v.1',
}

function icon(name) {
  const ns = 'http://www.w3.org/2000/svg'
  const el = document.createElementNS(ns, 'svg')
  el.setAttribute('viewBox', '0 0 24 24')
  el.setAttribute('aria-hidden', 'true')
  el.setAttribute('class', 'icon')
  const path = document.createElementNS(ns, 'path')
  path.setAttribute('d', paths[name])
  el.append(path)
  return el
}

// Treat upstream names, UUIDs and log fields as plain text throughout.
function el(tag, attributes, ...children) {
  const node = document.createElement(tag)
  if (typeof attributes === 'string') node.className = attributes
  else for (const [name, value] of Object.entries(attributes || {})) {
    if (name.startsWith('on')) node.addEventListener(name.slice(2), value)
    else node.setAttribute(name, value)
  }
  node.append(...children.flat().filter(c => c != null && c !== false))
  return node
}

function button(label, action, cls = 'text-link', symbol, id) {
  return el('button', {type: 'button', class: cls, onclick: action, ...(id && {id})}, label, symbol && icon(symbol))
}

const number = new Intl.NumberFormat(undefined, {maximumFractionDigits: 2})
const short = new Intl.NumberFormat('en', {notation: 'compact', maximumSignificantDigits: 3})
const timeOf = new Intl.DateTimeFormat(undefined, {timeStyle: 'medium', hourCycle: 'h23'})
const dateOf = new Intl.DateTimeFormat(undefined, {dateStyle: 'medium', timeStyle: 'medium', hourCycle: 'h23'})
const fmt = n => n == null ? '—' : number.format(n)
const compact = n => n == null ? '—' : (n >= 100000 ? short.format(n) : fmt(n))
// A single check-in over a long CI or backup window can round to zero.
function rate(value, unit) {
  if (value >= 1 || !value) return [value, unit + '/s']
  if (value * 60 >= 1) return [value * 60, unit + '/min']
  return [value * 3600, unit + '/h']
}
const perSecond = n => n > 0 && n < .01 ? '<0.01' : fmt(n)
const time = t => t ? timeOf.format(t) : '—'
const date = t => t ? dateOf.format(t) : '—'
const refused = s => s.queueFull + s.limitRejected + s.unavailable
const valid = (s, value) => s.seconds > 0 ? value : null
const checkins = s => valid(s, s.added + s.updated)
const batchRate = s => s.seconds > 0 ? s.batches / s.seconds : null
const batchMean = s => s.batches > 0 ? (s.added + s.updated) / s.batches : null
const rowName = (name, cls = '') => el('span', {class: 'name ' + cls, title: name}, name)
const pill = (label, tone) => el('span', 'pill ' + tone, label)
const small = text => el('span', 'muted', text)

function duration(s) {
  if (s == null) return '—'
  const sec = Math.max(0, Math.round(s))
  if (sec < 60) return sec + 's'
  const minutes = Math.floor(sec / 60)
  if (minutes < 60) return minutes + 'm' + (sec % 60 ? ' ' + sec % 60 + 's' : '')
  return Math.floor(minutes / 60) + 'h' + (minutes % 60 ? ' ' + minutes % 60 + 'm' : '')
}

function p95(s) {
  if (s.p95 == null) return '—'
  const value = s.p95 < .001 ? fmt(s.p95 * 1e6) + ' µs' : fmt(s.p95 * 1e3) + ' ms'
  return (s.above ? '> ' : '') + value
}

function notice(text, tone = '') {
  return el('div', 'notice ' + tone, icon(tone === 'warn' ? 'alert' : 'info'), el('span', '', text))
}

function empty(title, body, symbol = 'info') {
  return el('div', 'empty', icon(symbol), el('strong', '', title), small(body))
}

function card(title, content, aside = null, cls = '') {
  return el('section', 'card ' + cls, el('div', 'card-head', el('h2', '', title), aside), content)
}

function list(entries) {
  return el('dl', 'facts', entries.map(([key,value]) => el('div', '', el('dt', '', key), el('dd', '', value))))
}

let page = 'overview', range = '15m', selected = '', query = ''
let serviceFilter = null, groupBySet = false, rankCount = 4
let sizing = null
let data, reports = [], timer, pending, paused = false, fault = '', reportProblem = ''
const reportHeader = 'Nomarch-Report-Version'
let reportVersion = null
let batch = 25, pipelineView = 'events'
const pipelineSort = {
  events: {order: 'incomplete', descending: true},
  batches: {order: 'mean', descending: false},
  capacity: {order: 'occupied', descending: true},
}
let chartMetric = 'throughput'
let reportWindow = null, matchedOnly = false
let mode = 'light'
const current = () => data.pipelines.find(row => row.name === selected)
function primaryReports() {
  const {from, to} = reportWindow || {from: data.at - data.range, to: data.at}
  return reports.filter(r => (!selected || r.pipeline === selected) && r.at > from && r.at <= to)
}
function relevant() {
  const list = primaryReports()
  return matchedOnly && page === 'reports' ? list.filter(r => r.match) : list
}
const selectedRows = () => data.pipelines.filter(row => !selected || row.name === selected)
// Rows can move between scrapes. Tie focus to the item, never to its rank.
function identifyReports(rows) {
  // Log copies can repeat a UUID in the same millisecond. Distinguish
  // occurrences without changing row keys when unrelated rows arrive.
  const seen = new Map()
  for (const r of rows) {
    const key = r.at + '-' + r.id + '-' + r.pipeline
    const occurrence = seen.get(key) || 0
    r.rowKey = 'loss-' + occurrence + '-' + r.at + '-' + r.id + '-' + encodeURIComponent(r.pipeline)
    seen.set(key, occurrence + 1)
  }
}

function metric(label, value, hint, name, tone, unit = '') {
  return el('article', 'card metric',
    el('div', 'metric-head', label, el('span', 'glyph ' + tone, icon(name))),
    el('div', 'metric-value', compact(value), value != null && unit ? el('span', '', unit) : null),
    el('div', 'metric-detail', hint))
}

// A reported zero means time-only retention. Missing gauges can fall
// back to the startup file, with that source shown in the capacity card.
const fileLimit = row => row?.definition ? row.definition.max_tracked_events ?? 0 : undefined
const idLimit = row => row?.trackingLimit ?? fileLimit(row)
const trackingWindow = row => row?.trackingWindow ?? row?.definition?.max_seconds_to_reach_end
const exceeded = row => idLimit(row) > 0 && row.tracked > idLimit(row)
const displayWindow = seconds => {
  if (seconds == null) return 'Unknown'
  if (!Number.isSafeInteger(seconds)) return 'Outside exact range'
  return seconds >= 3600 && seconds % 60 ? fmt(seconds) + 's' : duration(seconds)
}

function trackingSource(row, value) {
  if (value != null) return paused || fault || data.problem ? 'Last sample' : 'Server'
  return row.definition ? (data.demo ? 'Demo' : 'File') : 'Unknown'
}

function comparableLimit(row) {
  const limit = idLimit(row)
  if (Number.isSafeInteger(limit) && limit > 0 && Number.isSafeInteger(row.tracked) && row.tracked <= limit) {
    return limit
  }
  return null
}

function occupied(fraction, row) {
  if (fraction == null) return '—'
  const percentage = 100 * fraction
  // Rounding a nearly full window to 100% can hide the last free slot.
  const label = percentage > 99.99 && fraction < 1 ? '>99.99%' :
    percentage > 0 && percentage < .01 ? '<0.01%' : fmt(percentage) + '%'
  return el('div', 'occupancy' + (fraction === 1 ? ' full' : ''), label,
    el('progress', {max: idLimit(row), value: row.tracked, 'aria-hidden': 'true'}))
}

function reportedSetting(text, row, sample) {
  const source = trackingSource(row, sample)
  if (source === 'Unknown') return source
  return el('div', 'setting', text, small(source))
}

const exactCount = n => Number.isSafeInteger(n) ? fmt(n) : 'Out of range'
const capacityFields = [
  ['occupied', 'Occupied', row => {
    const limit = comparableLimit(row)
    return limit && row.tracked / limit
  }, occupied],
  ['tracked', 'Tracked IDs', row => row.tracked, exactCount],
  ['limit', 'ID limit', row => idLimit(row) || null, (_, row) => {
    const limit = idLimit(row)
    return reportedSetting(limit === 0 ? 'Uncapped' : exactCount(limit), row, row.trackingLimit)
  }],
  ['free', 'Free slots', row => {
    const limit = comparableLimit(row)
    return limit && limit - row.tracked
  }],
  ['window', 'Window', trackingWindow, (seconds, row) => reportedSetting(displayWindow(seconds), row, row.trackingWindow)],
  ['queued', 'Queued', row => row.queued],
  ['limitRejected', 'ID refusals', row => valid(row, row.limitRejected), (n, row) =>
    n ? intakeLink(row, fmt(n), 'limit') : fmt(n)],
]

function trackingNote(row) {
  const file = row.definition
  const windowFrom = trackingSource(row, row.trackingWindow)
  const limitFrom = trackingSource(row, row.trackingLimit)
  const text = windowFrom === limitFrom ? windowFrom + ' · Window ' + displayWindow(trackingWindow(row)) :
    'Window · ' + windowFrom + ' (' + displayWindow(trackingWindow(row)) + ') / Limit · ' + limitFrom
  const differences = []
  if (file && row.trackingWindow != null && row.trackingWindow !== file.max_seconds_to_reach_end) {
    differences.push('a window of ' + displayWindow(file.max_seconds_to_reach_end))
  }
  if (file && row.trackingLimit != null && row.trackingLimit !== fileLimit(row)) {
    const limit = fileLimit(row)
    differences.push(!limit ? 'no ID limit' : Number.isSafeInteger(limit) ? 'a limit of ' + fmt(limit) + ' IDs' : 'a limit outside the exact range')
  }
  return [el('span', 'muted tracking-source', text), differences.length ?
    notice('Using reported values where they differ. The file specifies ' + differences.join(' and ') + '.', 'warn') : null]
}

function metrics() {
  const s = data.summary
  const cap = idLimit(current())
  const seen = s.seconds > 0
  const wait = 'Waiting for a second sample'
  const [checkins, checkinUnit] = rate(s.rate, '')
  const [completed, completionUnit] = rate(s.completeRate, ' IDs')
  const observed = s.added + s.updated
  return el('div', 'metrics',
    metric('Check-ins', valid(s, checkins), seen ? fmt(observed) + (observed === 1 ? ' observation' : ' observations') : wait, 'pulse', 'teal', checkinUnit),
    metric('Completed', valid(s, s.completed), seen ? fmt(completed) + completionUnit : wait, 'check', 'blue'),
    metric('Tracked IDs', s.tracked, cap === 0 ? 'No ID limit' : cap && Number.isSafeInteger(cap) ? fmt(cap) + ' capacity' : 'In the live window', 'stack', 'indigo'),
    metric('Incomplete', valid(s, s.incomplete), seen ? fmt(s.suppressed) + ' suppressed at startup' : wait, 'alert', s.incomplete > 0 ? 'orange' : 'teal'))
}

function activityChart() {
  const s = data.summary
  const choices = [
    ['throughput', 'Throughput', s.added + s.updated + s.completed, 'No check-ins'],
    ['incomplete', 'Incomplete IDs', s.incomplete, 'No incomplete IDs'],
    ['rejected', 'Intake issues', refused(s), 'No intake issues'],
    ['batches', 'Batch size', s.batches, 'No processed batches'],
  ]
  const picker = el('select', {id: 'chart-metric', 'aria-label': 'Chart metric', onchange: event => {
    chartMetric = event.target.value
    history.replaceState(null, '', link(page))
    updateNavigation()
    render()
  }}, choices.map(([key, name]) => new Option(name, key)))
  picker.value = chartMetric
  const heading = el('label', 'chart-choice', picker, icon('down'))
  const [, , total, message] = choices.find(([key]) => key === chartMetric)
  const quiet = !fault && !data.problem && !data.gaps && !total
  const graph = s.seconds > 0 ?
    el('div', 'chart-body', el('div', {id: 'plot', class: 'plot', 'data-metric': chartMetric}),
      quiet && el('div', 'quiet', el('strong', '', message), small(duration(s.seconds) + ' observed'))) :
    empty('Collecting samples', 'The chart needs two readings without a gap.', 'pulse')
  const unit = chartMetric === 'incomplete' ? 'ID' : 'batch'
  const plural = total === 1 ? '' : unit === 'ID' ? 's' : 'es'
  const sizes = chartMetric === 'batches'
  const mean = valid(s, batchMean(s))
  const label = sizes
    ? fmt(mean) + (mean === 1 ? ' check-in/batch' : ' check-ins/batch')
    : fmt(valid(s, total)) + ' ' + unit + plural
  const legend = chartMetric === 'throughput'
    ? el('div', 'legend', el('span', 'volume', 'Check-ins/s'), el('span', 'done', 'Completed/s'))
    : el('div', 'legend', el('span', sizes ? 'size' : 'count', label +
      ' · ' + duration(countPeriod(data) / 1000) + ' bars'))
  const inspect = s.seconds > 0 && total > 0 && (chartMetric === 'incomplete'
    ? data.log.enabled && !data.log.problem && !reportProblem
    : chartMetric === 'rejected' && Boolean(data.intake?.length))
  const hint = inspect && el('div', 'chart-actions',
    el('span', {id: 'inspect-tip'}, chartMetric === 'rejected'
      ? 'Select a bar or press Enter for the breakdown.'
      : 'Select a bar or press Enter to see loss reports for that interval.'),
    chartMetric === 'rejected' && button('Latest issue', () => {
      const latest = latestIntake(data)
      if (latest) openIntake(latest)
      else showToast('No intake issues in the visible samples')
    }, 'text-link', 'arrow', 'latest-intake'))
  return card(heading, [graph, hint], legend, 'chart')
}

function issueState() {
  if (reportProblem || data.log.problem) return empty('Reports unavailable', reportProblem || data.log.problem, 'alert')
  if (!data.log.enabled) return empty('Individual reports are off', 'Use -reports with a Nomarch stdout file to inspect missing services.')
  if (!relevant().length) {
    if (matchedOnly && page === 'reports') {
      if (data.comparison?.problem) return empty('Comparison unavailable', 'Select All to see the primary reports.', 'alert')
      return empty('No shared IDs in this selection', 'Check the time range, both log files and their retention.', 'find')
    }
    if (reportWindow) return empty('No retained reports in this interval', 'Check nearby times in the full range. A log entry can precede its scrape or fall outside retention.', 'find')
    if (data.summary.incomplete > 0) return empty('No matching log entries', 'Metrics show incomplete IDs. Check the file, its timestamps and retention.', 'alert')
    return empty('No reports in this range', 'Try another pipeline or a longer time range.', 'check')
  }
  return null
}

function compareTotals() {
  const {summary, lifetime, selected, started, at, gaps} = data
  const seen = summary.seconds > 0
  const count = (name, key) => [name, summary[key], lifetime[key]]
  const events = [
    ['Check-ins', summary.added + summary.updated, lifetime.added + lifetime.updated],
    count('New IDs', 'added'), count('Updates and retries', 'updated'),
    count('Completed', 'completed'), count('Expired', 'expired'),
    count('Reported incomplete', 'incomplete'), count('Startup suppression', 'suppressed'),
  ]
  const batches = [
    count('Processed', 'batches'), count('Queue full', 'queueFull'),
    count('ID limit reached', 'limitRejected'), count('Unavailable or unconfirmed', 'unavailable'),
  ]
  const heading = label => el('th', {scope: 'col'}, label)
  const group = (name, rows) => el('tbody', '',
    el('tr', '', el('th', {colspan: 3, scope: 'rowgroup'}, name)),
    rows.map(([label, recent, total]) => el('tr', '',
      el('th', {scope: 'row'}, label), el('td', '', seen ? exactCount(recent) : '—'), el('td', '', exactCount(total)))))
  const status = [
    seen ? duration(summary.seconds) + ' observed' : 'Waiting for two good samples',
    gaps ? fmt(gaps) + (gaps === 1 ? ' gap' : ' gaps') : '',
    started && at ? 'Uptime ' + duration(at / 1000 - started) : '',
  ].filter(Boolean)
  const body = [
    el('div', 'count-scope', el('strong', '', selected || 'All pipelines'), small(status.join(' · '))),
    el('table', {class: 'count-table', 'aria-label': 'Range and startup totals'},
      el('thead', '', el('tr', '', heading('Count'), heading('Last ' + range), heading('Since start'))),
      group('Events', events), group('Batches', batches)),
    small('Last good sample · ' + date(at)),
  ]
  const counts = [...events, ...batches]
  const larger = seen && counts.some(([, recent, total]) => recent > total)
  if (larger || data.recentGaps?.some(gap => gap.reason === 'restart')) {
    body.push(notice('The range can include activity before a restart or counter reset. Since start uses only the latest counters.', 'warn'))
  } else {
    body.push(small('The range uses valid sample intervals. Since start includes work before the dashboard connected.'))
  }
  if (counts.some(([, recent, total]) => !Number.isSafeInteger(total) || (seen && !Number.isSafeInteger(recent)))) {
    body.push(notice('Out of range means the browser cannot display the exact integer. Check the original counters on Nomarch.', 'warn'))
  }
  showDetail('Compare totals', body)
}

function compareButton() {
  return button('Compare totals', compareTotals, 'text-link', 'arrow', 'compare-totals')
}

function totals() {
  const c = data.lifetime
  const age = data.started && data.at ? duration(data.at / 1000 - data.started) : ''
  return card('Since Nomarch started', list([
    ['New IDs', fmt(c.added)], ['Updates and retries', fmt(c.updated)],
    ['Completed', fmt(c.completed)], ['Reported incomplete', fmt(c.incomplete)],
    ['Processed batches', fmt(c.batches)], ['Check-ins per batch', fmt(batchMean(c))],
    ['Batches refused or unconfirmed', fmt(refused(c))],
  ]), el('div', 'totals-actions', age && small('Uptime ' + age), page !== 'pipelines' && compareButton()), 'totals')
}

function lossPreview() {
  if (!data.log.enabled) return totals()
  const view = button('View all', () => navigate('reports'), 'text-link', 'arrow', 'view-reports')
  const rows = relevant().slice(0, 3).map(r =>
    el('button', {id: r.rowKey, class: 'recent-row', onclick: () => openReport(r)},
      el('span', 'loss-indicator'), el('span', 'recent-label', rowName(r.missing.join(', ')), rowName(r.pipeline, 'muted')),
      el('time', {title: date(r.at)}, time(r.at)), icon('right')))
  const body = issueState() || el('div', 'recent-body', rows)
  return card('Recent losses', body, view, 'recent')
}

// Keep refreshes and direct bookmarks from taking focus. Only an
// explicit table link should move the user to the chart after loading.
let intakeTarget = null

function intakeLink(row, label, reason = 'any') {
  const destination = link('overview', row.name, null, range, 'rejected')
  const cls = reason === 'limit' ? 'refusal-count' : 'pill orange'
  const context = reason === 'limit' ? label + (row.limitRejected === 1 ? ' ID refusal' : ' ID refusals') : label
  const action = (context === 'Check intake' ? '' : context + '. ') + 'Check intake for ' + row.name
  return el('a', {class: cls, id: 'intake-' + encodeURIComponent(row.name),
    href: destination, 'aria-label': action, onclick: event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
      // A phone user can be several screens below the chart.
      if (location.hash === destination) {
        event.preventDefault()
        render(reason)
      } else {
        intakeTarget = {destination, reason}
      }
    }}, label, icon('arrow'))
}

function pipelineStatus(s, view) {
  const cap = idLimit(s)
  if (exceeded(s) || (cap && !Number.isSafeInteger(cap))) return pill('Check config', 'orange')
  // In Capacity the nonzero refusal count is already the link.
  const linkHere = s.seconds && refused(s) && !(view === 'capacity' && s.limitRejected)
  if (cap && s.tracked === cap) {
    return linkHere ? intakeLink(s, 'At limit') : pill('At limit', 'orange')
  }
  if (!s.seconds) return pill('Waiting', 'gray')
  if (refused(s)) return linkHere ? intakeLink(s, 'Check intake') : pill('ID refusals', 'orange')
  if (s.incomplete) return pill('Losses', 'orange')
  if (!s.added && !s.updated && !s.tracked) return pill('Idle', 'gray')
  return pill('Active', 'teal')
}

function table(head, rows, cls = '') {
  return el('div', {class: 'scroll', tabindex: '0', role: 'region', 'aria-label': 'Scrollable table'},
    el('table', cls, el('thead', '', el('tr', '', head)), el('tbody', '', rows)))
}

const pipelineTables = {events: 'Events', batches: 'Batches', capacity: 'Capacity'}

function pipelineViews() {
  return el('div', {class: 'segments', role: 'group', 'aria-label': 'Pipeline metrics'},
    Object.entries(pipelineTables).map(([key, label]) => el('button', {
      type: 'button', id: 'view-' + key, 'aria-pressed': pipelineView === key, onclick: () => {
        if (pipelineView === key) return
        pipelineView = key
        history.replaceState(null, '', link(page))
        updateNavigation()
        render()
      },
    }, label)))
}

function pipelines() {
  const view = page === 'overview' ? 'events' : pipelineView
  const {order, descending} = pipelineSort[view]
  const fields = view === 'capacity' ? capacityFields : view === 'batches' ? [
    ['batches', 'Batches', s => valid(s, s.batches)],
    ['batchRate', 'Batches/s', batchRate, perSecond],
    ['checkins', 'Check-ins', checkins],
    ['mean', 'Mean size', s => valid(s, batchMean(s))],
  ] : [
    ['rate', 'Check-ins/s', s => valid(s, s.rate), perSecond],
    ['tracked', 'Tracked IDs', s => s.tracked],
    ['completed', 'Completed', s => valid(s, s.completed)],
    ['incomplete', 'Incomplete', s => valid(s, s.incomplete)],
  ]
  if (view !== 'capacity') {
    fields.push(['p95', 'Batch p95', s => s.p95, (_, s) => p95(s)], ['queued', 'Queued', s => s.queued])
  }
  const columns = [['name', 'Pipeline', s => s.name], [null, 'Status'], ...fields]
  const sortBy = key => {
    pipelineSort[view] = {order: key, descending: order === key ? !descending : key !== 'name'}
    render()
  }
  const picker = el('select', {id: 'mobile-sort', 'aria-label': 'Sort pipelines', onchange: e => sortBy(e.target.value)},
    columns.filter(([key]) => key).map(([key, title]) => new Option(title, key)))
  picker.value = order
  const reverse = button(descending ? 'Descending ↓' : 'Ascending ↑', () => sortBy(order), 'text-link')
  reverse.id = 'direction'
  const sortMenu = el('div', 'mobile-sort', el('label', '', 'Sort by ', picker), reverse)
  const headers = columns.map(([key, title]) => {
    if (!key) return el('th', {scope: 'col'}, title)
    const attrs = {scope: 'col'}
    if (order === key) attrs['aria-sort'] = descending ? 'descending' : 'ascending'
    const toggle = button(title + (key === order ? descending ? ' ↓' : ' ↑' : ''), () => sortBy(key), 'sort')
    toggle.id = 'sort-' + key
    return el('th', attrs, toggle)
  })
  const get = columns.find(([key]) => key === order)[2]
  const items = selectedRows().sort((a, b) => {
    const x = get(a), y = get(b)
    if (x == null && y != null) return 1
    if (x != null && y == null) return -1
    const value = order === 'name' ? x.localeCompare(y) : x - y
    return (descending ? -value : value) || a.name.localeCompare(b.name)
  })
  const cellStyle = (key, s) => {
    if (key === 'occupied') return 'share'
    if ((key === 'incomplete' || key === 'limitRejected') && valid(s, s[key])) return 'loss'
    return ''
  }
  const rows = items.map(s => {
    const choose = () => navigate('pipelines', s.name)
    const name = el('button', {class: 'row-link', id: 'row-' + encodeURIComponent(s.name), onclick: choose}, icon('pipeline'), rowName(s.name))
    return el('tr', '',
      el('th', {scope: 'row'}, name),
      el('td', 'state', pipelineStatus(s, view)),
      fields.map(([key, label, read, format = fmt]) => el('td', cellStyle(key, s),
        el('span', 'cell-label', label), format(read(s), s))))
  })
  const action = page === 'overview'
    ? button('Inspect pipelines', () => navigate('pipelines'), 'text-link', 'arrow', 'inspect-pipelines')
    : pipelineViews()
  const note = page === 'pipelines' && el('p', 'subhead', {
    capacity: 'Completed IDs use slots until expiry. Select an ID refusal count to see when batches were refused.',
    batches: 'Mean size counts check-ins per processed batch, including retries. A dash means there was no measurement.',
    events: 'Select a name for service details.',
  }[view])
  return card('Pipelines', [note, sortMenu, table(headers, rows, 'pipelines')], action, 'pipeline-list')
}

function overview() {
  return [metrics(), el('div', 'split', activityChart(), lossPreview()), pipelines()]
}

function mapButton(def, report) {
  return button('Service map', () => {
    $('map-body').replaceChildren(serviceMap(def, report, el, icon))
    $('service-map').showModal()
    $('service-map').scrollTop = 0
  }, 'text-link', 'pipeline', report ? 'map-report' : 'map-pipeline')
}

function serviceList(def, report) {
  if (!def) return empty('Service details unavailable', 'Use -config with the matching Nomarch config.json to see service names and dependencies.', 'pipeline')
  const losses = !report && data.log.enabled && !reportProblem && !data.log.problem ? relevant() : []
  return el('ol', 'services', def.services.map((service, i) => {
    const seen = report?.mask.at(-i - 1) === '1'
    let status = pill(service.required ? 'Required' : 'Optional', service.required ? 'indigo' : 'gray')
    if (report) {
      status = report.missing.includes(service.name) ? pill('Missing', 'orange') : seen ? pill('Seen', 'teal') : pill('Unseen', 'gray')
    }
    const children = service.children || []
    const missed = losses.filter(r => r.pipeline === def.name && r.missing.includes(service.name)).length
    const inspect = () => {
      groupBySet = false
      serviceFilter = lossGroup(def.name, [service.name], false)
      navigate('reports', def.name)
    }
    return el('li', '', el('span', 'bit', 'Bit ' + i),
      el('div', 'service-name', el('strong', '', service.name),
        children.length && !report ? small('Next · ' + children.join(', ')) : null,
        missed ? button(missed + (missed === 1 ? ' loss report' : ' loss reports'), inspect, 'text-link', 'arrow', 'service-' + i) : null), status)
  }))
}

// Use decimal arithmetic so, for example, 0.14 x 100 requires 14 slots.
// The result is the steady arrival count rounded up to a whole ID.
function neededSlots(rate, seconds) {
  if (!/^(?:\d+(?:\.\d+)?|\.\d+)$/.test(rate) || !/^\d+$/.test(seconds) || BigInt(seconds) === 0n) return null
  const [whole, fraction = ''] = rate.split('.')
  const scale = 10n ** BigInt(fraction.length)
  return (BigInt(whole + fraction) * BigInt(seconds) + scale - 1n) / scale
}

function capacity(row, summary) {
  const limit = idLimit(row)
  const used = summary.tracked
  const window = trackingWindow(row)
  if (!Number.isSafeInteger(used) || (window != null && !Number.isSafeInteger(window)) ||
      (limit != null && !Number.isSafeInteger(limit)) || (limit > 0 && used > limit)) {
    return card('ID capacity', empty('Check the configuration', 'The sample and configured limits cannot be compared reliably.', 'alert'))
  }
  const meter = limit ? el('progress', {class: 'capacity-bar', max: limit, value: used, 'aria-label': 'Tracked IDs as a share of the configured limit'}) : null
  const current = el('div', 'usage',
    el('strong', '', fmt(used) + ' tracked'),
    small(limit == null ? 'Limit unknown' : limit ? fmt(limit - used) + ' slots free' : 'No ID limit'))
  const average = summary.seconds ? summary.added / summary.seconds : 0
  const initialRate = average > 0 ? String(Number(average.toPrecision(5))) : ''
  const input = (id, mode, value, placeholder) => el('input', {
    id, type: 'text', inputmode: mode, value, placeholder, maxlength: 24,
    autocomplete: 'off', spellcheck: false, 'aria-describedby': 'estimate',
  })
  const arrivals = input('new-rate', 'decimal', sizing?.rate ?? initialRate, 'e.g. 20')
  const horizon = input('window-seconds', 'numeric', sizing?.seconds ?? window ?? '', 'e.g. 300')
  const estimate = el('output', {id: 'estimate', for: 'new-rate window-seconds'})
  const reset = button('Reset', () => { sizing = null; render() }, 'text-link', null, 'reset-estimate')
  function update() {
    const rate = arrivals.value.trim()
    const slots = neededSlots(rate, horizon.value.trim())
    estimate.className = 'estimate'
    if (slots == null) {
      estimate.textContent = rate ? 'Use a nonnegative rate and a positive whole number of seconds.' :
        'Enter a peak rate to size the window.'
      return
    }
    const difference = limit ? BigInt(limit) - slots : null
    const detail = difference == null ? 'before burst allowance' : difference > 0n ? fmt(difference) + ' below the limit' :
      difference === 0n ? 'at the configured limit' : fmt(-difference) + ' above the limit'
    if (difference != null && difference <= 0n) estimate.classList.add('over')
    estimate.replaceChildren(el('strong', '', fmt(slots) + (slots === 1n ? ' slot' : ' slots')), ' · ' + detail)
  }
  for (const field of [arrivals, horizon]) {
    field.oninput = () => {
      sizing = {rate: arrivals.value, seconds: horizon.value}
      update()
    }
  }
  update()
  const fields = el('div', 'sizing-fields', el('label', '', 'New IDs / second', arrivals),
    el('label', '', 'Window (seconds)', horizon))
  const tip = small(window == null ? 'Window unknown. Enter a duration to estimate the required slots. Allow room for bursts.' :
    'Reset uses the recent average and configured window. Allow room for bursts. Estimates never change Nomarch.')
  const content = el('div', 'capacity', trackingNote(row), current, meter,
    el('div', 'sizing-head', el('h3', '', 'Estimate required slots'), reset),
    fields, estimate, tip)
  return card('ID capacity', content, limit ? pill(fmt(limit) + ' limit', used === limit ? 'orange' : 'gray') : null, 'sizing')
}

function logOutput(row) {
  const file = row.definition
  const live = !data.demo
  const server = paused || fault || data.problem ? 'Last sample' : 'Server'
  const label = value => value == null ? 'Unknown' : value ? 'On' : 'Off'
  const header = name => el('th', {scope: 'col'}, name)
  const columns = [header('Log output'), live && header(server), file && header(live ? 'File' : 'Demo')]
  let conflict = false
  function setting(name, value, configured) {
    const expected = configured !== false
    const differs = live && file && value != null && value !== expected
    if (differs) conflict = true
    return el('tr', '', el('th', {scope: 'row'}, name),
      live && el('td', differs ? 'loss' : value == null ? 'muted' : '', label(value)),
      file && el('td', '', label(expected)))
  }
  const table = el('table', {'aria-label': 'Logging settings'}, el('thead', '', el('tr', '', columns)),
    el('tbody', '', setting('Completions', row.completionLogging, file?.log_completions),
      setting('Batch metadata', row.metadataLogging, file?.log_metadata)))
  const cautions = []
  if (conflict) cautions.push('The server and file disagree. Check the instance and the files loaded at startup.')
  if (live && row.metadataLogging == null && file?.log_metadata === false) {
    cautions.push('Metadata logging is unconfirmed. Older servers can ignore this setting and still log tags and IDs.')
  }
  return el('div', 'log-output', table, cautions.length ? notice(cautions.join(' '), 'warn') : null)
}

function inspections() {
  const s = data.summary, row = current(), def = row?.definition
  const times = button('Time breakdown', () => {
    showDetail('Batch processing times', processingTimes(data, {el, fmt, date, duration, small, empty, p95}))
  }, 'text-link', 'timer', 'batch-times')
  times.setAttribute('aria-haspopup', 'dialog')
  const sizeLink = el('a', {id: 'batch-history', class: 'text-link', href: link('overview', selected, null, range, 'batches')},
    'Size history', icon('arrow'))
  const batches = card('Batch processing', list([
    ['Accepted batches processed', fmt(valid(s, s.batches))], ['Batches per second', perSecond(batchRate(s))],
    ['Check-ins per batch', fmt(valid(s, batchMean(s)))], ['Processing time · p95', p95(s)],
    ['Waiting now', fmt(s.queued)], ['Queue full', fmt(valid(s, s.queueFull))],
    ['ID limit reached', fmt(valid(s, s.limitRejected))], ['Unavailable or unconfirmed', fmt(valid(s, s.unavailable))],
  ]), el('div', 'batch-actions', times, sizeLink), 'batch-details')
  const movement = card('Event counts', list([
    ['Check-ins', fmt(checkins(s))], ['Check-ins per second', perSecond(valid(s, s.rate))],
    ['New IDs', fmt(valid(s, s.added))], ['Updates and retries', fmt(valid(s, s.updated))],
    ['Completions', fmt(valid(s, s.completed))], ['All expiries', fmt(valid(s, s.expired))],
    ['Reported incomplete', fmt(valid(s, s.incomplete))], ['Suppressed during startup', fmt(valid(s, s.suppressed))],
  ]), compareButton())
  const sections = [el('div', 'pair', movement, batches)]
  if (selected) {
    const note = def ? 'Window ' + displayWindow(trackingWindow(row)) : ''
    const back = button('All pipelines', () => navigate('pipelines', ''), 'text-link', null, 'all-pipelines')
    const services = card(selected, el('div', '', def && el('div', 'subhead map-action', note, mapButton(def)),
      row && logOutput(row), serviceList(def)), back)
    const hasSettings = row && (trackingWindow(row) != null || idLimit(row) != null)
    sections.unshift(hasSettings ? el('div', 'pair', services, capacity(row, s)) : services)
    sections.push(el('div', 'split', activityChart(), lossPreview()))
  } else {
    sections.unshift(pipelines())
  }
  return sections
}

function showToast(message) {
  $('toast').textContent = message
  clearTimeout(showToast.timer)
  showToast.timer = setTimeout(() => { $('toast').textContent = '' }, 2600)
}

function grafanaURL(pipeline, interval = reportWindow) {
  const link = new URL(data.grafana)
  if (pipeline) link.searchParams.set('var-pipeline', pipeline)
  if (interval) {
    // A ten-second bar can be shorter than Grafana's scrape interval.
    // Keep a full window around the incident, bounded by the last sample.
    const end = Math.min(data.at, interval.to + data.range / 2)
    link.searchParams.set('from', Math.max(0, end - data.range))
    link.searchParams.set('to', end)
  }
  return link.href
}

function otherLog(match) {
  const box = el('section', 'other-log', el('h3', '', 'Same pipeline and UUID in both logs'))
  if (match.primary !== 1 || match.other !== 1) {
    box.append(small('Primary log · ' + match.primary + '   /   Second log · ' + match.other),
      small('This UUID appears more than once. Check the original timestamps before pairing attempts.'))
    return box
  }
  box.append(small('Missing in the second log · ' + dateOf.format(match.at)),
    el('div', 'chips', match.missing.map(name => pill(name, 'orange'))),
    el('code', 'mask', match.mask),
    small('Check whether the workers sent this attempt to different instances. Confirm the service order and timestamps on both.'))
  return box
}

function showDetail(title, body) {
  const opener = document.activeElement
  const scope = location.hash
  $('dialogTitle').textContent = title
  $('detailBody').replaceChildren(...body)
  $('detail').showModal()
  $('detail').scrollTop = 0
  // A refresh that was already in flight can replace the opener. Let
  // native focus restoration win unless the original control disappeared.
  if (opener?.id) $('detail').addEventListener('close', () => {
    if (!opener.isConnected && location.hash === scope && document.activeElement === document.body) {
      $(opener.id)?.focus({preventScroll: true})
    }
  }, {once: true})
}

function openGaps() {
  const explanations = {
    restart: ['Process start time changed', 'Check the rollout or restart time. Counters from different process lifetimes cannot be compared.'],
    scrape: ['Collection was interrupted', 'Check the connection to Nomarch and the collector clock between these two samples.'],
    delay: ['Samples arrived late', 'The readings were more than two polling intervals apart. Check for suspension or a delayed collector.'],
    missing: ['Pipeline missing from a sample', 'Check whether this pipeline was added, removed or renamed. Confirm the UI is reading one instance.'],
    buckets: ['Histogram boundaries changed', 'Compare the batch processing buckets across builds. A common layout is needed to calculate p95.'],
    histogram: ['Inconsistent histogram counts', 'A bucket count fell or the changes could not describe a valid set of batches. Check for a restart or mixed instances.'],
    counter: ['Counter decreased', 'Check for a restart or a switch to another Nomarch instance.'],
  }
  const gaps = data.recentGaps
  const items = gaps.map(gap => {
    const [title, tip] = explanations[gap.reason] || ['Sample gap', 'Check the source readings for this interval.']
    const when = intervalLabel(gap)
    const seconds = (gap.to - gap.from) / 1000
    const span = seconds < 60 ? fmt(seconds) + 's' : duration(seconds)
    const pipeline = gap.pipeline && button(rowName(gap.pipeline), () => {
      $('detail').close()
      navigate('pipelines', gap.pipeline)
    }, 'text-link gap-pipeline', 'arrow')
    const grafana = data.grafana && el('a', {class: 'text-link', target: '_blank', rel: 'noopener noreferrer',
      'aria-label': 'Open in Grafana for ' + when, href: grafanaURL(gap.pipeline || selected, gap)},
      'Open in Grafana', icon('external'))
    return el('li', '',
      el('div', 'gap-title', el('h3', '', title), pill(span, 'orange')),
      small(when), el('p', '', tip),
      gap.affected > 1 && small('Showing the first of ' + fmt(gap.affected) + ' affected pipelines.'),
      (pipeline || grafana) && el('div', 'gap-actions', pipeline, grafana))
  })
  const count = gaps.length === data.gaps ? fmt(data.gaps) + (data.gaps === 1 ? ' interval' : ' intervals')
    : 'Latest ' + fmt(gaps.length) + ' of ' + fmt(data.gaps) + ' intervals'
  showDetail('Skipped intervals', [
    el('p', 'gap-summary', count + ' · ' + (data.selected || 'All pipelines')),
    small('The range summary skips these intervals. Check worker logs for activity during a gap.'),
    el('ol', {class: 'gap-list', 'aria-label': 'Most recent gaps'}, items),
  ])
}

function openIntake(interval) {
  const rows = data.intake.filter(row => row.through === interval.to)
    .sort((a, b) => refused(b) - refused(a) || a.pipeline.localeCompare(b.pipeline))
  const reasons = [
    ['queueFull', 'Queue full', 'The queue rejected the batch. Check for bursts or slow report writes, then retry with backoff.'],
    ['limitRejected', 'ID limit reached', 'The whole batch was refused. Check the number of new IDs and the tracking window. Completed IDs still use slots.'],
    ['unavailable', 'Unavailable or unconfirmed', 'The processor was unavailable or its reply was lost. Check the client response and original UUIDs before retrying.'],
  ]
  const count = n => fmt(n) + (n === 1 ? ' batch' : ' batches')
  const timing = intervalLabel(interval)
  const samples = fmt(interval.samples) + (interval.samples === 1 ? ' sample' : ' samples')
  const body = [
    el('div', 'intake-heading', el('strong', '', timing),
      small(count(interval.count) + ' · ' + samples)),
  ]
  if (interval.gaps) body.push(notice('Partial data. Counts include only valid samples.'))
  if (rows.reduce((total, row) => total + refused(row), 0) !== interval.count) {
    body.push(notice('The breakdown and chart disagree. Refresh to get a new sample.', 'warn'))
    showDetail('Intake issues', body)
    return
  }
  const items = rows.map(row => {
    const inspect = button(rowName(row.pipeline), () => {
      $('detail').close()
      navigate('pipelines', row.pipeline)
    }, 'text-link', 'arrow')
    const chips = reasons.filter(([key]) => row[key]).map(([key, name]) =>
      pill(name + ' · ' + fmt(row[key]), 'orange'))
    return el('li', '', inspect, el('div', 'chips', chips))
  })
  body.push(el('ul', {class: 'intake-pipelines', 'aria-label': 'Affected pipelines'}, items))
  body.push(el('h3', '', 'What to check'))
  for (const [key, name, tip] of reasons) {
    if (rows.some(row => row[key])) body.push(el('p', 'intake-tip', el('strong', '', name + '. '), tip))
  }
  if (data.grafana) {
    const pipeline = rows.length === 1 ? rows[0].pipeline : selected
    body.push(el('a', {class: 'text-link intake-grafana', target: '_blank', rel: 'noopener noreferrer',
      href: grafanaURL(pipeline, interval)}, 'Open in Grafana', icon('external')))
  }
  showDetail('Intake issues', body)
}

function lookupButton(id) {
  const run = () => openLookup(data, id || query, {el, icon, pill, date, small, notice})
  return button(id ? 'Look up this UUID' : 'Look up UUID', run, 'text-link lookup-trigger', 'find', id ? 'lookup-report' : 'lookup-open')
}

function openReport(r) {
  const copy = button('Copy UUID', async () => {
    try {
      await navigator.clipboard.writeText(r.id)
      showToast('UUID copied')
      copy.textContent = 'Copied'
    } catch {
      const selection = window.getSelection()
      const selectionRange = document.createRange()
      selectionRange.selectNodeContents($('eventID'))
      selection.removeAllRanges()
      selection.addRange(selectionRange)
      copy.textContent = 'UUID selected'
    }
  }, 'text-link', 'copy')
  const def = data.pipelines.find(s => s.name === r.pipeline)?.definition
  const chips = el('div', 'chips', r.missing.map(name => pill(name, 'orange')))
  const body = [
    el('div', 'detail-name', rowName(r.pipeline), small(date(r.at))),
    el('div', 'id-line', el('code', {id: 'eventID'}, r.id), copy),
    ...(data.log.lookup ? [lookupButton(r.id)] : []),
    el('h3', '', r.match ? 'Missing in the primary log' : 'Missing required services'), chips,
    el('h3', '', 'Observed mask'), el('code', 'mask', r.mask),
    ...(r.match ? [otherLog(r.match)] : []),
  ]
  if (def) {
    const mismatch = def.services.filter((s, i) => s.required && r.mask.at(-i-1) !== '1').map(s => s.name)
    if (mismatch.length === r.missing.length && mismatch.every(name => r.missing.includes(name)) &&
        !r.mask.slice(2, -def.services.length).includes('1')) {
      body.push(el('div', 'map-action', small(r.match ? 'Primary log at expiry' : 'Services at expiry'), mapButton(def, r)),
        serviceList(def, r), el('p', 'subhead', 'Bit names use the loaded config. Confirm the service order matched when this event expired.'))
    } else {
      body.push(notice('The loaded configuration differs from this report. Use the missing names in the original report.', 'warn'))
    }
  }
  if (data.pipelines.some(p => p.name === r.pipeline)) {
    const inspect = button('Inspect pipeline', () => {
      $('detail').close()
      navigate('pipelines', r.pipeline)
    }, 'primary', 'arrow')
    if (data.grafana) {
      body.push(el('div', 'report-actions',
        el('a', {class: 'text-link', target: '_blank', rel: 'noopener noreferrer', href: grafanaURL(r.pipeline)},
          'Open in Grafana', icon('external')), inspect))
    } else body.push(inspect)
  }
  showDetail('Loss report', body)
}

// Use a structural key. Names can include punctuation, repeat in another
// pipeline, or appear in a different order after a config change.
function lossGroup(pipeline, names, exact) {
  names = [...names].sort()
  const key = JSON.stringify([pipeline, exact, names])
  return {pipeline, names, exact, key}
}

function matchesGroup(report, group) {
  if (report.pipeline !== group.pipeline) return false
  if (!group.exact) return report.missing.includes(group.names[0])
  return lossGroup(report.pipeline, [...new Set(report.missing)], true).key === group.key
}

function groupName(name) {
  // HTML collapses spaces. Preserve differences between names like
  // "cache", "cache " and "cache  worker" in the visible and spoken labels.
  if (name !== name.trim() || /  |[\t\r\n]/.test(name)) return JSON.stringify(name).replaceAll(' ', '\\u0020')
  return / \+ | and |["\\,]/.test(name) ? JSON.stringify(name) : name
}

function groupLabels({pipeline, names}) {
  // Match the service map when available. Otherwise keep the canonical
  // order even if a newer report lists the same services in reverse.
  let ordered = names
  if (names.length > 1) {
    const def = data.pipelines.find(row => row.name === pipeline)?.definition
    if (def) {
      const bit = new Map(def.services.map((service, i) => [service.name, i]))
      ordered = [...names].sort((a, b) => (bit.get(a) ?? 32) - (bit.get(b) ?? 32))
    }
  }
  return ordered.map(groupName)
}

function missingServices() {
  const items = relevant()
  if (!items.length || data.log.problem || reportProblem) return null
  const groups = new Map()
  for (const {pipeline, missing} of items) {
    const unique = [...new Set(missing)]
    // One multi-service report contributes to several service counts
    // but to exactly one combination.
    for (const names of groupBySet ? [unique] : unique.map(name => [name])) {
      const group = lossGroup(pipeline, names, groupBySet)
      if (!groups.has(group.key)) groups.set(group.key, {...group, count: 0})
      groups.get(group.key).count++
    }
  }
  const ranked = Array.from(groups.values()).sort((a, b) => b.count - a.count || a.key.localeCompare(b.key))
  const buttons = ranked.slice(0, rankCount).map(group => {
    const {key, count} = group
    const pipeline = groupName(group.pipeline)
    const labels = groupLabels(group)
    const active = serviceFilter?.key === key
    const choose = () => {
      serviceFilter = active ? null : group
      batch = 25
      render()
    }
    const label = (groupBySet ? 'Exactly ' : '') + labels.join(' and ')
    return el('button', {class: 'rank', id: 'group-' + encodeURIComponent(key), onclick: choose,
      'aria-label': label + ' in ' + pipeline + ', ' + count + (count === 1 ? ' report' : ' reports'), 'aria-pressed': active},
      rowName(labels.join(' + ')), el('strong', 'loss', fmt(count)), rowName(pipeline, 'muted'),
      el('progress', {value: count, max: items.length, 'aria-hidden': true}))
  })
  const groupButton = (label, exact) => el('button', {id: exact ? 'by-set' : 'by-service',
    'aria-pressed': exact === groupBySet, onclick: () => {
      if (groupBySet === exact) return
      groupBySet = exact
      serviceFilter = null
      rankCount = 4
      batch = 25
      render()
    }}, label)
  const mode = el('div', {class: 'segments', role: 'group', 'aria-label': 'Group missing services'},
    groupButton('Services', false), groupButton('Combinations', true))
  const size = items.length + (items.length === 1 ? ' retained report' : ' retained reports')
  const more = Math.min(4, ranked.length - buttons.length)
  const footer = ranked.length > 4 && el('div', 'rank-pages',
    small('Showing ' + buttons.length + ' of ' + ranked.length + (groupBySet ? ' combinations' : ' services')),
    rankCount > 4 && button('Top 4', () => { rankCount = 4; render(); $('more-groups')?.focus() }, 'text-link', null, 'top-groups'),
    more > 0 && button('Show ' + more + ' more', () => {
      rankCount += more
      render()
      document.querySelectorAll('.rank')[buttons.length]?.focus()
    }, 'text-link', null, 'more-groups'))
  const classes = 'ranks' + (buttons.length > 4 ? ' expanded' : '') + (groupBySet ? ' combinations' : '')
  return card(groupBySet ? 'Missing combinations' : 'Most missed services',
    [el('div', classes, buttons), footer],
    el('div', 'rank-options', small(size), mode), 'rank-panel')
}

function clearService() {
  serviceFilter = null
  batch = 25
  render()
  $('query')?.focus()
}

function reportTable() {
  const term = query.trim().toLowerCase()
  const list = relevant().filter(r => {
    if (serviceFilter && !matchesGroup(r, serviceFilter)) return false
    return [r.pipeline, r.id, ...r.missing].some(label => label.toLowerCase().includes(term))
  })
  const rows = list.slice(0, batch).map(r =>
    el('tr', '',
      el('td', '', el('time', {title: date(r.at)}, time(r.at))),
      el('td', '', rowName(groupName(r.pipeline)), r.match && pill('Both logs', 'indigo')),
      el('td', '', rowName(r.missing.map(groupName).join(', '), 'loss')),
      el('td', '', el('button', {id: r.rowKey, class: 'row-link', onclick: () => openReport(r)},
        el('code', '', r.id), icon('right')))))
  const head = ['Reported', 'Pipeline', 'Missing services', 'Event UUID'].map(v => el('th', {scope: 'col'}, v))
  const showMore = button('Show 25 more', () => { batch += 25; updateReportList() }, 'secondary', null, 'show-more')
  const caption = el('div', 'results', small('Showing ' + rows.length + ' of ' + list.length + ' reports'), list.length > rows.length ? showMore : null)
  if (!list.length) return issueState() || empty('No matching reports', 'Clear your filters or change the pipeline and time range.', 'find')
  return el('div', '', table(head, rows, 'report-table'), caption)
}

function updateReportList() {
  $('results').replaceChildren(reportTable())
}

function intervalLabel({from, to}) {
  const format = new Intl.DateTimeFormat(undefined, {
    year: 'numeric', month: 'short', day: 'numeric', hourCycle: 'h23',
    hour: '2-digit', minute: '2-digit', second: '2-digit',
    fractionalSecondDigits: from % 1000 || to % 1000 ? 3 : undefined,
  })
  return format.formatRange(from, to)
}

function intervalFilter() {
  if (!reportWindow) return null
  return el('section', {class: 'card interval-filter', 'aria-label': 'Report interval'},
    icon('timer'), el('div', '', el('strong', '', intervalLabel(reportWindow)),
      small('Filtered by log time. A scrape can count a loss in a neighboring interval.')),
    button('Show full ' + range, () => navigate('reports'), 'text-link', 'arrow', 'clear-time'))
}

function logComparison() {
  const info = data.comparison
  if (!info || !data.log.enabled) return null
  const primary = primaryReports()
  const matches = primary.filter(r => r.match).length
  const option = (active, label) => el('button', {id: active ? 'show-matches' : 'show-primary',
    'aria-pressed': matchedOnly === active, onclick: () => {
      if (matchedOnly === active) return
      matchedOnly = active
      serviceFilter = null
      rankCount = 4
      batch = 25
      render()
    }}, label)
  const issue = reportProblem || data.log.problem || info.problem
  const status = issue ? 'Comparison unavailable' : 'Compare loss reports'
  const hint = issue ? info.problem || 'Check the primary report reader.' :
    'Match on pipeline and UUID. The table uses times and counts from the primary log.' +
      (info.partial ? ' The second log has limited history.' : '')
  const controls = el('div', {class: 'segments', role: 'group', 'aria-label': 'Compare logs'},
    option(false, 'All · ' + primary.length), option(true, issue ? 'Both logs' : 'Both logs · ' + matches))
  return el('section', {class: 'card log-comparison', 'aria-label': 'Second log'},
    el('div', 'compare-info', el('strong', '', status), small(hint)), controls)
}

function lossReports() {
  const search = el('input', {type: 'search', id: 'query', placeholder: 'Find a UUID, pipeline or service', 'aria-label': 'Find a UUID, pipeline or service', autocomplete: 'off'})
  search.value = query
  search.oninput = () => {query = search.value; batch = 25; updateReportList()}
  const field = data.log.enabled ? el('label', 'search', icon('find'), search) : null
  const header = data.log.lookup ? el('div', 'lookup-tools', lookupButton(), field) : field
  const filter = serviceFilter && el('div', 'applied-filter',
    el('span', '', serviceFilter.exact ? 'Missing exactly ' : 'Missing ',
      el('strong', '', groupLabels(serviceFilter).join(' + ')), ' in ', el('strong', '', groupName(serviceFilter.pipeline))),
    button('Clear filter', clearService, 'text-link', null, 'clear-service'))
  const result = el('div', {id: 'results'}, reportTable())
  let note = 'Aggregate counts are available on Overview. Individual event IDs require a local report file.'
  if (data.log.enabled) {
    note = (groupBySet ? 'Each report belongs to one combination. ' : 'One report can name several missing services. ') +
      'Counts use the current selection before search. Select a UUID to inspect its service mask.'
  }
  return [intervalFilter(), logComparison(), missingServices(), card('Incomplete events', [filter, result], header, 'report-panel'), el('p', 'muted', note)].filter(Boolean)
}

function processChart(metric) {
  const cpu = metric === 'cpu'
  const available = data.processBars.some(b => cpu ? b.cpuIntervals : b.rssSamples)
  const title = cpu ? 'CPU usage' : 'Resident memory'
  const unit = cpu ? 'Mean mCPU' : 'Peak MiB'
  const legend = el('div', 'legend', el('span', metric, unit + ' · ' + duration(countPeriod(data) / 1000) + ' bars'))
  if (!available) {
    const hint = cpu ? 'CPU usage needs two consecutive readings from the same process.'
      : 'The server supplied no resident memory samples in this range.'
    return card(title, empty(cpu ? 'No CPU interval' : 'No memory sample', hint, 'pulse'), null, 'chart resource')
  }
  const graph = el('div', {id: 'plot-' + metric, class: 'plot', 'data-metric': metric,
    'data-label': cpu ? 'average CPU usage' : 'highest sampled resident memory'})
  const note = cpu ? '1,000 mCPU equals one core. Each bar averages the observed time.'
    : 'Each bar shows the highest reading. A spike between scrapes can go unseen.'
  return card(title, [graph, el('div', 'chart-actions', note)], legend, 'chart resource')
}

function connection() {
  const live = data.demo ? 'Generated sample data' : 'Nomarch HTTP API'
  const health = fault || data.problem ? 'Offline' : data.at ? 'Connected' : 'Starting'
  const fileStatus = data.log.enabled ? (data.log.problem || 'Enabled') : 'Disabled'
  const logRows = [['Report reader', fileStatus], ['Reports retained', data.log.count + ' / 500'], ['History limited', data.log.partial ? 'Yes' : 'No']]
  if (data.log.lookup) logRows.push(['UUID lookup', data.demo ? 'Demo examples' : 'Primary log · latest 2 MiB'])
  if (data.comparison) {
    logRows.push(['Second log', data.comparison.problem || 'Enabled'],
      ['Second log retained', data.comparison.count + ' / 500'],
      ['Second log limited', data.comparison.partial ? 'Yes' : 'No'])
  }
  return [
    el('div', 'pair',
      card('Collector', list([
        ['Source', live], ['Nomarch version', data.version || '—'], ['Sample interval', duration(data.interval / 1000)],
        ['Last attempt', date(data.attempt)], ['Last good sample', date(data.at)], ['Skipped intervals', fmt(data.gaps)],
      ]), pill(health, health === 'Connected' ? 'teal' : 'orange')),
      card('Nomarch process', list([
        ['Uptime', data.started && data.at ? duration(data.at / 1000 - data.started) : '—'],
        ['CPU · last interval', data.cores == null ? '—' : data.cores.toFixed(3) + ' cores'],
        ['Resident memory', data.rss == null ? '—' : fmt(data.rss / 1048576) + ' MiB'],
        ['Observed pipelines', fmt(data.pipelines.length)], ['With service definitions', fmt(data.pipelines.filter(s => s.definition).length)],
        ['Valid time in range', duration(data.summary.seconds)],
      ]), icon('server'))),
    data.processBars?.length ? el('div', 'pair', processChart('cpu'), processChart('memory')) : null,
    el('div', 'pair',
      data.at ? totals() : null,
      card('Individual reports', list(logRows))),
      card('About these numbers', el('div', 'copy',
        el('p', '', 'Rates use the valid intervals in the selected range. A counter reset or missed scrape leaves a gap. Tracked IDs and queue depth use the latest sample. Startup totals include activity before the dashboard connected.'),
        el('p', '', 'Batch p95 estimates processor time from histogram buckets. It excludes queue wait and expiry. CPU and memory refer to the entire Nomarch process.'))),
    notice(data.demo ? 'Demo mode generates metrics and matching loss reports in memory. It never contacts a running Nomarch instance.' :
      'The collector only reads GET / and GET /metrics. Use -config for service definitions and -reports for individual losses. Restart the UI to change sources.'),
  ].filter(Boolean)
}

function notices() {
  const banners = []
  if (fault || data?.problem) {
    const stale = data?.at ? ' Showing the last good sample from ' + date(data.at) + '.' : ''
    banners.push(notice((fault || data.problem) + '.' + stale, 'warn'))
  }
  if (paused) banners.push(notice('Automatic updates are paused in this tab. The collector is still running.'))
  if (data?.configured) {
    const matches = data.pipelines.filter(p => p.definition).length
    if (matches !== data.configured || matches !== data.pipelines.length) {
      banners.push(notice('The config and live pipeline names differ. Check the source and reload the matching config before using service details or limits.', 'warn'))
    } else if (selectedRows().some(exceeded)) {
      banners.push(notice('Tracked IDs exceed a configured limit. Check that the config belongs to this Nomarch process.', 'warn'))
    }
  }
  if (data?.gaps) {
    const count = fmt(data.gaps) + (data.gaps === 1 ? ' interval' : ' intervals')
    const inspect = data.recentGaps?.length ? button('See why', openGaps, 'text-link', 'arrow', 'show-gaps') : null
    banners.push(notice(['Skipped ' + count + ' in this range. ', inspect]))
  }
  if (page === 'reports' && data?.log.partial) banners.push(notice('Report history is limited. Older entries may have rotated out or exceeded the read limit.'))
  if (page === 'reports' && (reportProblem || data?.log.problem)) banners.push(notice(reportProblem || data.log.problem, 'warn'))
  $('status').replaceChildren(...banners)
}

function updateHeader() {
  const problem = fault || data.problem
  $('source').className = problem ? 'offline' : ''
  $('sourceName').textContent = problem ? 'Disconnected' : data.demo ? 'Demo traffic' : data.at ? 'Connected' : 'Connecting'
  $('sourceInfo').textContent = problem ? 'Waiting to reconnect' : 'Sampled every ' + duration(data.interval / 1000)
  $('pipelineCount').textContent = data.pipelines.length || ''
  $('mode').hidden = !data.demo
  $('mode').className = 'pill indigo'
  $('mode').textContent = 'Demo'
  $('grafana').hidden = !data.grafana
  if (data.grafana) {
    $('grafana').href = grafanaURL()
    $('grafana').title = reportWindow ? 'Open the surrounding ' + range + ' in Grafana in a new tab' :
      'Open this time range in Grafana in a new tab'
  }
  else $('grafana').removeAttribute('href')
  $('updated').textContent = data.at ? (problem ? 'Last good sample ' : 'Updated ') + time(data.at) +
    '  ·  ' + (data.summary.seconds > 0 ? duration(data.summary.seconds) + ' observed' : 'Waiting for rate data') : 'Waiting for a sample'
  const select = $('pipeline')
  const pipelines = ['', ...data.pipelines.map(s => s.name)]
  if (select.options.length !== pipelines.length || pipelines.some((name, i) => select.options[i]?.value !== name)) {
    select.replaceChildren(...pipelines.map(name => new Option(name || 'All pipelines', name)))
  }
  select.value = selected
  select.disabled = !data.pipelines.length
}

function render(intakeFocus) {
  notices()
  if (!data) {
    if (fault) {
      $('source').className = 'offline'
      $('sourceName').textContent = 'Disconnected'
      $('sourceInfo').textContent = 'Waiting to reconnect'
      $('updated').textContent = 'Dashboard unavailable'
      $('content').replaceChildren(empty('Cannot reach the dashboard', 'Check the UI process and try refreshing.', 'alert'))
    }
    return
  }
  const focus = intakeFocus ? null : document.activeElement?.id
  const cursor = intakeFocus ? latestIntake(data, intakeFocus) : cursorState()
  const selection = ['query', 'new-rate', 'window-seconds'].includes(focus)
    ? [$(focus).selectionStart, $(focus).selectionEnd] : null
  const scroll = document.querySelector('.scroll')?.scrollLeft || 0
  updateHeader()
  let contents
  if (!data.at && page !== 'connection') {
    contents = [el('div', 'card', empty(data.problem ? 'Waiting for Nomarch' : 'Collecting the first sample',
      'Check the connection and the configured Nomarch address.', 'server'),
      el('div', 'retry', button('Connection details', () => navigate('connection'), 'text-link', 'arrow')))]
  } else {
    contents = {overview, pipelines: inspections, reports: lossReports, connection}[page]()
  }
  $('content').replaceChildren(...contents)
  plot($('content').querySelectorAll('.plot'), data, cursor, $('inspect-tip') ? interval => {
    if (interval.metric === 'rejected') openIntake(interval)
    else location.hash = link('reports', selected, interval)
  } : null)
  if (intakeFocus) {
    const target = $('plot')?.querySelector('.cursor') ?? $('chart-metric')
    target?.focus({preventScroll: true})
    target?.closest('.chart')?.scrollIntoView({block: 'center'})
    if (intakeFocus === 'limit' && !cursor) showToast('No ID refusals remain in the visible samples')
  }
  if (focus && $(focus) && $(focus) !== document.activeElement) {
    $(focus).focus({preventScroll: true})
    if (selection) $(focus).setSelectionRange(...selection)
  }
  const container = document.querySelector('.scroll')
  if (container) container.scrollLeft = scroll
}

async function load({intakeFocus} = {}) {
  clearTimeout(timer)
  pending?.abort()
  const request = new AbortController()
  pending = request
  const expiry = setTimeout(() => request.abort(), 9000)
  const settings = {cache: 'no-store', signal: request.signal}
  try {
    const pipeline = page === 'connection' ? '' : selected
    const charts = page === 'overview' || (page === 'pipelines' && pipeline !== '')
    const params = new URLSearchParams({range, pipeline})
    if (!charts) params.set('view', page === 'connection' ? 'process' : 'summary')
    if (page === 'pipelines') params.set('timings', '1')
    const res = await fetch('/api/state?' + params, settings)
    if (request !== pending) return
    if (res.status === 404 && pipeline) {
      showToast('That pipeline is no longer available')
      navigate(page, '')
      return
    }
    if (!res.ok) throw new Error('State unavailable')
    const next = await res.json()
    let rows = [], revision = null, issue = ''
    if (next.log.enabled && (charts || page === 'reports')) {
      if (reportVersion && res.headers.get(reportHeader) === reportVersion) {
        // Reapply the time and pipeline filters to the retained rows.
        rows = reports
        revision = reportVersion
      } else {
        try {
          const response = await fetch('/api/reports', settings)
          if (!response.ok) throw new Error('Reports unavailable')
          const list = await response.json()
          identifyReports(list)
          rows = list
          // A poll can finish between these requests. Only the second
          // response knows the version of the rows we actually received.
          revision = response.headers.get(reportHeader)
        } catch {
          issue = 'Could not read individual loss reports.'
        }
      }
    }
    if (request !== pending) return
    data = next
    if (!data.comparison) matchedOnly = false
    reports = rows
    reportVersion = revision
    reportProblem = issue
    fault = ''
  } catch {
    if (request !== pending) return
    fault = 'Dashboard connection failed'
  } finally {
    clearTimeout(expiry)
    if (pending === request) {
      pending = null
      schedule()
      render(fault ? undefined : intakeFocus)
    }
  }
}

function schedule() {
  clearTimeout(timer)
  if (paused || document.hidden) return
  timer = setTimeout(() => {
    if ($('detail').open || $('service-map').open || $('lookup').open) schedule()
    else load()
  }, Math.max(2000, data?.interval || 3000))
}

function link(next, pipeline = selected, interval = null, nextRange = range, metric = chartMetric) {
  const params = new URLSearchParams()
  if (pipeline && next !== 'connection') params.set('pipeline', pipeline)
  if (nextRange !== '15m') params.set('range', nextRange)
  if (next === 'pipelines' && pipelineView !== 'events') params.set('table', pipelineView)
  if ((next === 'overview' || next === 'pipelines') && metric !== 'throughput') {
    params.set('chart', metric === 'rejected' ? 'intake' : metric)
  }
  if (interval) {
    params.set('after', interval.from)
    params.set('through', interval.to)
  }
  return '#' + next + (params.size ? '?' + params : '')
}

function navigate(next, pipeline = selected, interval = null) {
  const hash = link(next, pipeline, interval)
  if (location.hash === hash) route()
  else location.hash = hash
}

function parseInterval(options) {
  const values = ['after', 'through'].map(key => options.get(key))
  if (!values.every(value => /^\d{1,15}$/.test(value))) return null
  const [from, to] = values.map(Number)
  // The widest chart column spans two minutes. Keep a pinned interval
  // fixed while the rolling range moves forward on subsequent refreshes.
  return to > from && to - from <= 120000 ? {from, to} : null
}

function route() {
  if (location.hash === '#main') {
    history.replaceState(null, '', link(page, selected, reportWindow))
    $('main').focus()
    return
  }
  const [section, params] = location.hash.slice(1).split('?')
  const options = new URLSearchParams(params)
  const next = Object.hasOwn(titles, section) ? section : 'overview'
  const pipeline = options.get('pipeline') || ''
  if (next === 'pipelines') {
    const table = options.get('table')
    pipelineView = Object.hasOwn(pipelineTables, table) ? table : 'events'
  }
  if (next === 'overview' || next === 'pipelines') {
    const chart = options.get('chart')
    chartMetric = chart === 'intake' ? 'rejected' : ['batches', 'incomplete'].includes(chart) ? chart : 'throughput'
  }
  const interval = next === 'reports' ? parseInterval(options) : null
  const intervalChanged = interval?.from !== reportWindow?.from || interval?.to !== reportWindow?.to
  if (next !== 'reports' || pipeline !== selected) {
    serviceFilter = null
    rankCount = 4
  }
  if (next !== 'reports') {
    groupBySet = false
    matchedOnly = false
  }
  if (next !== 'pipelines' || pipeline !== selected) sizing = null
  const nextRange = ['5m', '15m', '1h'].includes(options.get('range')) ? options.get('range') : '15m'
  if (next !== page || selected !== pipeline || nextRange !== range || intervalChanged) {
    if (page !== next) {
      query = ''
      window.scrollTo(0, 0)
      $('main').focus({preventScroll: true})
    }
    // Never display a previous selection's values under a new filter.
    data = null
    $('grafana').hidden = true
    $('grafana').removeAttribute('href')
    batch = 25
    plot(null)
    $('content').replaceChildren(el('div', 'empty card', 'Loading samples…'))
  }
  page = next
  reportWindow = interval
  range = nextRange
  selected = pipeline
  if ($('lookup').open) $('lookup').close()
  if ($('service-map').open) $('service-map').close()
  if ($('detail').open) $('detail').close()
  document.title = titles[page] + ' · Nomarch'
  $('title').textContent = titles[page]
  $('pipelineWrap').hidden = page === 'connection'
  updateNavigation()
  document.querySelectorAll('[data-range]').forEach(button => {
    button.setAttribute('aria-pressed', !reportWindow && button.dataset.range === range)
  })
  const intakeFocus = intakeTarget?.destination === location.hash ? intakeTarget.reason : undefined
  intakeTarget = null
  load({intakeFocus})
}

function updateNavigation() {
  document.querySelectorAll('nav a').forEach(a => {
    const key = a.hash.slice(1).split('?')[0]
    a.href = link(key)
    if (page === key) a.setAttribute('aria-current', 'page')
    else a.removeAttribute('aria-current')
  })
}

function theme(name) {
  mode = name === 'dark' ? 'dark' : 'light'
  document.documentElement.dataset.theme = mode
  $('theme').replaceChildren(icon(mode === 'dark' ? 'sun' : 'moon'), mode === 'dark' ? 'Light mode' : 'Dark mode')
  try { localStorage.setItem('nomarch-theme', mode) } catch {}
}

document.querySelectorAll('[data-icon]').forEach(holder => holder.replaceWith(icon(holder.dataset.icon)))
$('pipeline').onchange = event => navigate(page, event.target.value, reportWindow)
$('ranges').onclick = event => {
  const value = event.target.dataset.range
  if (!value || (value === range && !reportWindow)) return
  location.hash = link(page, selected, null, value)
}
$('pause').onclick = () => {
  paused = !paused
  const label = paused ? 'Resume automatic updates' : 'Pause automatic updates'
  $('pause').title = label
  $('pause').setAttribute('aria-label', label)
  $('pause').replaceChildren(icon(paused ? 'play' : 'pause'))
  if (paused) {
    clearTimeout(timer)
    // The current settings become a snapshot as soon as collection is paused here.
    if (page === 'pipelines') render()
    else notices()
  } else load()
}
$('refresh').onclick = load
for (const [id, close, body] of [['detail', 'close', 'detailBody'], ['service-map', 'close-map', 'map-body'], ['lookup', 'close-lookup', 'lookup-body']]) {
  const modal = $(id)
  $(close).onclick = () => modal.close()
  modal.onclose = () => {
    if (!modal.open) $(body).replaceChildren()
  }
  modal.onclick = event => {
    if (event.target !== modal) return
    const rect = modal.getBoundingClientRect()
    if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) modal.close()
  }
}
$('theme').onclick = () => theme(mode === 'dark' ? 'light' : 'dark')
let initial
try { initial = localStorage.getItem('nomarch-theme') } catch {}
theme(initial || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'))
window.addEventListener('hashchange', route)
document.addEventListener('visibilitychange', () => {
  if (document.hidden) clearTimeout(timer)
  else if (!paused) load()
})
route()

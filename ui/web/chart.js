// The server computes the deltas. A gap breaks both paths, including
// the shaded area, so an outage never looks like an idle interval.
const svgNS = 'http://www.w3.org/2000/svg'
const clock = new Intl.DateTimeFormat(undefined, {hour: '2-digit', minute: '2-digit', hourCycle: 'h23'})
const full = new Intl.DateTimeFormat(undefined, {timeStyle: 'medium', hourCycle: 'h23'})
const precise = new Intl.DateTimeFormat(undefined, {hour: '2-digit', minute: '2-digit', second: '2-digit',
  fractionalSecondDigits: 3, hourCycle: 'h23'})
const rateLabel = new Intl.NumberFormat(undefined, {maximumFractionDigits: 3})
const tickLabel = new Intl.NumberFormat('en', {notation: 'compact', maximumSignificantDigits: 3})

function svg(tag, attrs, content) {
  const el = document.createElementNS(svgNS, tag)
  for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value)
  if (content != null) el.textContent = content
  return el
}

function ceiling(n) {
  if (n <= 0) return 1
  const unit = 10 ** Math.floor(Math.log10(n / 4))
  return 4 * unit * [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find(x => 4 * unit * x >= n)
}

// Keep the columns on fixed clock boundaries as the range advances.
// Assign a delta to the end of its sample interval, like History.view.
export function countPeriod(data) {
  return data.barPeriod || Math.max(Math.ceil(data.interval / 1000) * 1000, data.range / 30)
}

function countBars(data, metric) {
  const bars = [], period = countPeriod(data)
  for (const p of data.points) {
    const at = Math.ceil(p.at / period) * period
    if (bars.at(-1)?.at !== at) {
      bars.push({at, metric, from: Math.max(at - period, data.at - data.range),
        to: Math.min(at, data.at), count: 0, samples: 0, gaps: 0})
    }
    const bar = bars.at(-1)
    if (p.gap) bar.gaps++
    else {
      if (metric !== 'batches') bar.count += p[metric]
      bar.samples++
    }
  }
  if (metric === 'batches') {
    const sizes = new Map(data.batchBars?.map(row => [row.through, row]))
    for (const bar of bars) {
      const row = sizes.get(bar.to)
      bar.batches = row?.batches || 0
      bar.checkins = row?.checkins || 0
      bar.count = bar.batches ? bar.checkins / bar.batches : null
    }
  }
  return bars
}

// Use the same clipped edges, sample gaps and counts as the visible bars.
// The last sample in a range can be quiet long after a refusal.
export function latestIntake(data, reason = 'any') {
  const bars = countBars(data, 'rejected')
  if (reason === 'limit') {
    const times = new Set(data.intake?.filter(row => row.limitRejected > 0).map(row => row.through))
    return bars.findLast(bar => bar.count > 0 && times.has(bar.to))
  }
  return bars.findLast(bar => bar.count > 0)
}

// Each bar ends on the same boundary as the activity charts. A short
// last bar keeps its full clock boundary as the keyboard cursor advances.
function processBars(data, metric) {
  const period = countPeriod(data)
  const cpu = metric === 'cpu'
  return data.processBars.map(row => {
    const at = Math.ceil(row.through / period) * period
    const samples = cpu ? row.cpuIntervals : row.rssSamples
    const count = !samples ? null : cpu ? 1000 * row.cpuSeconds / row.seconds : row.rss / 1048576
    return {at, metric, from: Math.max(at - period, data.at - data.range), to: row.through,
      count, samples, seconds: row.seconds,
      gaps: row.gap || samples < row.samples}
  })
}

function describe(p) {
  if (p.metric) {
    // A range edge can include just a fraction of the first or last second.
    const format = p.from % 1000 || p.to % 1000 ? precise : full
    const title = format.format(p.from) + ' – ' + format.format(p.to)
    if (p.metric === 'cpu' || p.metric === 'memory') {
      const cpu = p.metric === 'cpu'
      if (!p.samples) return title + (cpu ? '\nNo CPU interval' : '\nNo memory sample')
      const value = p.count > 0 && p.count < .001 ? '<0.001' : rateLabel.format(p.count)
      const reading = value + (cpu ? ' mCPU average' : ' MiB highest sample')
      const unit = cpu ? ' interval' : ' sample'
      const coverage = p.samples + unit + (p.samples === 1 ? '' : 's') +
        (cpu ? ' · ' + rateLabel.format(p.seconds) + ' s observed' : '')
      return [title, reading, coverage + (p.gaps ? ' · Partial data' : '')].join('\n')
    }
    if (!p.samples) return title + '\nSample gap'
    const samples = p.samples + (p.samples === 1 ? ' sample' : ' samples') + (p.gaps ? ' · Partial data' : '')
    if (p.metric === 'batches') {
      if (!p.batches) return [title, 'No processed batches', samples].join('\n')
      const totals = rateLabel.format(p.checkins) + (p.checkins === 1 ? ' check-in' : ' check-ins') +
        ' in ' + rateLabel.format(p.batches) + (p.batches === 1 ? ' batch' : ' batches')
      const mean = rateLabel.format(p.count) + (p.count === 1 ? ' check-in/batch' : ' check-ins/batch')
      return [title, mean, totals, samples].join('\n')
    }
    const unit = p.metric === 'incomplete' ? 'incomplete ID' + (p.count === 1 ? '' : 's')
      : (p.count === 1 ? 'batch' : 'batches') + ' refused or unconfirmed'
    return [title, p.count + ' ' + unit, samples].join('\n')
  }
  if (p.gap) return full.format(p.at) + ' · Sample gap'
  return [
    full.format(p.at),
    rateLabel.format(p.rate) + ' check-ins/s',
    rateLabel.format(p.completeRate) + ' completions/s',
    p.incomplete + ' incomplete',
    p.rejected + ' rejected or unavailable',
  ].join('\n')
}

// Remember the sample under keyboard inspection while the series advances.
// Once it ages out, fall back to the earliest available point.
export function cursorState() {
  const cursor = document.activeElement
  if (!cursor?.classList.contains('cursor')) return null
  return {id: cursor.parentElement.id, at: Number(cursor.dataset.at), hidden: cursor.parentElement.querySelector('.tooltip').hidden}
}

function track(root, points, left, right, x, y, chart, previous, inspect) {
  const guide = svg('g', {visibility: 'hidden'})
  const arrow = svg('line', {y1: 7, y2: '87%', class: 'guide'})
  const keys = points[0].metric ? ['count'] : ['rate', 'completeRate']
  const dots = keys.map(key => svg('circle', {class: key + ' ring', r: 4.5}))
  guide.append(arrow, ...dots)
  chart.append(guide)
  const label = document.createElement('div')
  label.className = 'tooltip'
  label.hidden = true
  const cursor = document.createElement('div')
  cursor.className = 'cursor'
  cursor.tabIndex = 0
  cursor.setAttribute('role', 'slider')
  const labelText = root.dataset.label || (points[0].metric ? 'an interval' : 'a sample')
  cursor.setAttribute('aria-label', 'Inspect ' + labelText + ' with the left and right arrows')
  if (inspect) cursor.setAttribute('aria-describedby', 'inspect-tip')
  cursor.setAttribute('aria-valuemin', 1)
  cursor.setAttribute('aria-valuemax', points.length)
  let index = points.length - 1
  if (previous && !previous.hidden) {
    const next = points.findIndex(p => p.at >= previous.at)
    if (next >= 0) index = next
  }
  function select(i) {
    index = Math.max(0, Math.min(points.length - 1, i))
    const p = points[index]
    cursor.dataset.at = p.at
    const at = p.metric ? (p.left + p.right) / 2 : x(p)
    guide.setAttribute('visibility', 'visible')
    arrow.setAttribute('x1', at)
    arrow.setAttribute('x2', at)
    for (const [j, key] of keys.entries()) {
      dots[j].setAttribute('cx', at)
      dots[j].setAttribute('cy', y(p[key]))
      dots[j].setAttribute('visibility', p.gap || p.samples === 0 || p[key] == null ? 'hidden' : 'visible')
    }
    label.textContent = describe(p)
    cursor.classList.toggle('inspectable', Boolean(inspect && p.count))
    label.hidden = false
    const offset = at + 13 + label.offsetWidth <= right ? at + 13 : at - label.offsetWidth - 13
    label.style.left = Math.max(0, Math.min(offset, root.clientWidth - label.offsetWidth)) + 'px'
    cursor.setAttribute('aria-valuenow', index + 1)
    cursor.setAttribute('aria-valuetext', label.textContent)
  }
  function hide() {
    guide.setAttribute('visibility', 'hidden')
    for (const dot of dots) dot.setAttribute('visibility', 'hidden')
    label.hidden = true
    cursor.classList.remove('inspectable')
  }
  cursor.setAttribute('aria-valuenow', index + 1)
  cursor.setAttribute('aria-valuetext', describe(points[index]))
  cursor.onfocus = () => select(index)
  cursor.onblur = hide
  cursor.onkeydown = event => {
    const targets = {ArrowLeft: index - 1, ArrowDown: index - 1, ArrowRight: index + 1, ArrowUp: index + 1, End: points.length - 1, Home: 0}
    if (event.key === 'Escape') hide()
    if (event.key === 'Enter' && inspect && !label.hidden && points[index].count) {
      event.preventDefault()
      inspect(points[index])
    }
    if (!Object.hasOwn(targets, event.key)) return
    event.preventDefault()
    select(targets[event.key])
  }
  // Releasing a touch sends pointerleave immediately. Keep the selected
  // value visible until another tap, a blur or Escape.
  cursor.onpointerleave = event => {
    if (event.pointerType !== 'touch') hide()
  }
  cursor.onpointercancel = () => {
    pressed = -1
    hide()
  }
  function columnAt(event) {
    const bounds = root.getBoundingClientRect()
    const pixel = event.clientX - bounds.left
    if (pixel < left || pixel > right || event.clientY - bounds.top > y(0) + 2) return -1
    // A narrow edge column can be drawn slightly wider than its time interval.
    const drawn = points.findIndex(p => pixel >= p.left && pixel <= p.right)
    return drawn >= 0 ? drawn : points.findIndex(p => pixel >= x({at: p.from}) && pixel <= x({at: p.to}))
  }
  let pressed = -1
  if (inspect) cursor.onclick = event => {
    const i = columnAt(event)
    if (i === pressed && points[i]?.count) inspect(points[i])
    pressed = -1
  }
  cursor.onpointerdown = cursor.onpointermove = event => {
    if (event.type === 'pointerdown') cursor.focus({preventScroll: true})
    if (points[0].metric) {
      const i = columnAt(event)
      if (event.type === 'pointerdown') pressed = i
      if (i < 0) hide()
      else select(i)
      return
    }
    const pixel = Math.max(left, Math.min(right, event.clientX - root.getBoundingClientRect().left))
    let lo = 0, hi = points.length - 1
    while (lo < hi) {
      const mid = (lo + hi) >> 1
      if (x(points[mid]) < pixel) lo = mid + 1
      else hi = mid
    }
    if (lo > 0 && pixel - x(points[lo - 1]) < x(points[lo]) - pixel) lo--
    select(lo)
  }
  root.append(cursor, label)
  if (previous) {
    cursor.focus({preventScroll: true})
    if (previous.hidden) hide()
  }
}

function draw(root, data, previous, inspect) {
  const w = root.clientWidth, h = root.clientHeight
  const metric = root.dataset.metric
  const counts = metric === 'incomplete' || metric === 'rejected'
  const process = metric === 'cpu' || metric === 'memory'
  const bars = counts || metric === 'batches' || process
  const points = process ? processBars(data, metric) : bars ? countBars(data, metric) : data.points
  if (!w || !h || !points.length) return
  const top = 11, bottom = h - 29, left = 47, right = w - 9
  const start = data.at - data.range
  const end = data.at
  const peak = Math.max(...points.map(p => bars ? p.count : Math.max(p.rate, p.completeRate)))
  const divisions = counts ? Math.max(1, Math.min(4, peak)) : 4
  const maximum = counts ? divisions * Math.max(1, Math.ceil(peak / divisions)) : ceiling(peak)
  const x = p => Math.max(left, left + (p.at - start) / (end - start) * (right - left))
  const y = value => bottom - value / maximum * (bottom - top)
  const chart = svg('svg', {width: w, height: h, 'aria-hidden': 'true'})
  for (let i = 0; i <= divisions; i++) {
    const value = maximum * i / divisions
    chart.append(svg('line', {class: 'grid-line', x1: left, x2: right, y1: y(value), y2: y(value)}),
      svg('text', {x: left - 9, y: y(value) + 4, 'text-anchor': 'end'}, tickLabel.format(value)))
  }
  const ticks = w < 400 ? 3 : 5
  for (let i = 0; i <= ticks; i++) {
    const at = start + i / ticks * (end - start)
    chart.append(svg('text', {x: x({at}), y: h - 4, 'text-anchor': i === ticks ? 'end' : (i === 0 ? 'start' : 'middle')}, clock.format(at)))
  }
  if (bars) {
    // Reserve a few pixels for the first and last visible columns even
    // if the range cuts through a tiny fraction of a period. Adjacent
    // columns share these boundaries so their pointer targets stay apart.
    const edge = at => at <= start ? left : at >= end ? right : Math.max(left + 3, Math.min(right - 3, x({at})))
    for (const p of points) {
      const x1 = edge(p.from), x2 = edge(p.to)
      const width = Math.max(2, (x2 - x1) * .78)
      p.left = Math.min(right - width, Math.max(left, (x1 + x2 - width) / 2))
      p.right = p.left + width
      if (p.gaps) chart.append(svg('rect', {class: 'partial', x: p.left, y: top, width, height: bottom - top}))
      if (p.samples && p.count != null) {
        const height = p.count ? Math.max(2, bottom - y(p.count)) : 2
        chart.append(svg('rect', {class: p.count ? 'bar count' : 'zero',
          x: p.left, y: bottom - height, width, height, rx: 2}))
      }
    }
    root.replaceChildren(chart)
    track(root, points, left, right, x, y, chart, previous, inspect)
    return
  }
  const gradient = svg('linearGradient', {id: 'volume', x1: 0, y1: 0, x2: 0, y2: 1})
  gradient.append(svg('stop', {offset: '0%', 'stop-color': 'currentColor', 'stop-opacity': '.19'}),
    svg('stop', {offset: '100%', 'stop-color': 'currentColor', 'stop-opacity': '.01'}))
  const defs = svg('defs', {})
  defs.append(gradient)
  chart.append(defs)
  const groups = [[]]
  for (const point of points) {
    if (point.gap) {
      groups.push([])
    } else {
      groups.at(-1).push(point)
    }
  }
  for (const key of ['rate', 'completeRate']) {
    for (const group of groups) {
      if (group.length === 0) continue
      if (group.length === 1) {
        chart.append(svg('circle', {class: key, cx: x(group[0]), cy: y(group[0][key]), r: 3}))
        continue
      }
      const d = 'M' + group.map(p => x(p).toFixed(2) + ',' + y(p[key]).toFixed(2)).join(' L')
      if (key === 'rate') {
        const closed = d + ' L' + x(group.at(-1)) + ',' + bottom + ' L' + x(group[0]) + ',' + bottom + ' Z'
        chart.append(svg('path', {d: closed, fill: 'url(#volume)'}))
      }
      chart.append(svg('path', {d, class: 'series ' + key, fill: 'none'}))
    }
  }
  root.replaceChildren(chart)
  track(root, points, left, right, x, y, chart, previous)
}

let resize
export function plot(roots, data, previous, inspect) {
  resize?.disconnect()
  if (!roots?.length) return
  const cursorFor = (root, state) => state && (state.id || 'plot') === root.id ? state : null
  resize = new ResizeObserver(entries => {
    for (const {target: root} of entries) {
      const svg = root.querySelector('svg')
      if (!svg || root.clientWidth !== Number(svg.getAttribute('width')) || root.clientHeight !== Number(svg.getAttribute('height'))) {
        draw(root, data, cursorFor(root, cursorState()), inspect)
      }
    }
  })
  for (const root of roots) {
    draw(root, data, cursorFor(root, previous), inspect)
    resize.observe(root)
  }
}

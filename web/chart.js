// The server computes the deltas. A gap breaks both paths, including
// the shaded area, so an outage never looks like an idle interval.
const svgNS = 'http://www.w3.org/2000/svg'
const clock = new Intl.DateTimeFormat(undefined, {hour: '2-digit', minute: '2-digit', hourCycle: 'h23'})
const full = new Intl.DateTimeFormat(undefined, {timeStyle: 'medium'})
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

function describe(p) {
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
  return {at: Number(cursor.dataset.at), hidden: cursor.parentElement.querySelector('.tooltip').hidden}
}

function track(root, points, left, right, x, y, chart, previous) {
  const guide = svg('g', {visibility: 'hidden'})
  const arrow = svg('line', {y1: 7, y2: '87%', class: 'guide'})
  const dots = ['rate', 'completeRate'].map(key => svg('circle', {class: key + ' ring', r: 4.5}))
  guide.append(arrow, ...dots)
  chart.append(guide)
  const label = document.createElement('div')
  label.className = 'tooltip'
  label.hidden = true
  const cursor = document.createElement('div')
  cursor.className = 'cursor'
  cursor.tabIndex = 0
  cursor.setAttribute('role', 'slider')
  cursor.setAttribute('aria-label', 'Inspect a sample with the left and right arrows')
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
    const at = x(p)
    guide.setAttribute('visibility', 'visible')
    arrow.setAttribute('x1', at)
    arrow.setAttribute('x2', at)
    for (const [j, value] of [p.rate, p.completeRate].entries()) {
      dots[j].setAttribute('cx', at)
      dots[j].setAttribute('cy', y(value))
      dots[j].setAttribute('visibility', p.gap ? 'hidden' : 'visible')
    }
    label.textContent = describe(p)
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
  }
  cursor.setAttribute('aria-valuenow', index + 1)
  cursor.setAttribute('aria-valuetext', describe(points[index]))
  cursor.onfocus = () => select(index)
  cursor.onblur = hide
  cursor.onkeydown = event => {
    const targets = {ArrowLeft: index - 1, ArrowDown: index - 1, ArrowRight: index + 1, ArrowUp: index + 1, End: points.length - 1, Home: 0}
    if (event.key === 'Escape') hide()
    if (!Object.hasOwn(targets, event.key)) return
    event.preventDefault()
    select(targets[event.key])
  }
  cursor.onpointerleave = hide
  cursor.onpointerdown = cursor.onpointermove = event => {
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

function draw(root, data, previous) {
  const w = root.clientWidth, h = root.clientHeight
  const points = data.points
  if (!w || !h || !points.length) return
  const top = 11, bottom = h - 29, left = 47, right = w - 9
  const start = data.at - data.range
  const end = data.at
  const maximum = ceiling(Math.max(...points.map(p => Math.max(p.rate, p.completeRate))))
  const x = p => Math.max(left, left + (p.at - start) / (end - start) * (right - left))
  const y = value => bottom - value / maximum * (bottom - top)
  const chart = svg('svg', {width: w, height: h, 'aria-hidden': 'true'})
  const gradient = svg('linearGradient', {id: 'volume', x1: 0, y1: 0, x2: 0, y2: 1})
  gradient.append(svg('stop', {offset: '0%', 'stop-color': 'currentColor', 'stop-opacity': '.19'}),
    svg('stop', {offset: '100%', 'stop-color': 'currentColor', 'stop-opacity': '.01'}))
  const defs = svg('defs', {})
  defs.append(gradient)
  chart.append(defs)
  for (let i = 0; i <= 4; i++) {
    const value = maximum * i / 4
    chart.append(svg('line', {class: 'grid-line', x1: left, x2: right, y1: y(value), y2: y(value)}),
      svg('text', {x: left - 9, y: y(value) + 4, 'text-anchor': 'end'}, tickLabel.format(value)))
  }
  const ticks = w < 400 ? 3 : 5
  for (let i = 0; i <= ticks; i++) {
    const at = start + i / ticks * (end - start)
    chart.append(svg('text', {x: x({at}), y: h - 4, 'text-anchor': i === ticks ? 'end' : (i === 0 ? 'start' : 'middle')}, clock.format(at)))
  }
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
export function plot(root, data, previous) {
  resize?.disconnect()
  if (!root) return
  draw(root, data, previous)
  resize = new ResizeObserver(() => {
    const svg = root.querySelector('svg')
    if (!svg || root.clientWidth !== Number(svg.getAttribute('width')) || root.clientHeight !== Number(svg.getAttribute('height'))) {
      draw(root, data, cursorState())
    }
  })
  resize.observe(root)
}

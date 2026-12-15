// Use the boundaries reported by this server. A different release or the
// demo may group processing times differently.
function boundary(seconds) {
  const [scale, unit] = seconds >= 1 ? [1, 's'] : seconds >= .001 ? [1000, 'ms'] :
    seconds >= .000001 ? [1e6, 'µs'] : [1e9, 'ns']
  const value = Number((seconds * scale).toPrecision(12))
  return value / scale === seconds ? value + ' ' + unit : seconds + ' s'
}

function band(lower, upper) {
  if (lower == null) return '≤ ' + upper
  if (upper == null) return '> ' + lower
  const [n, unit] = lower.split(' ')
  return (upper.endsWith(' ' + unit) ? n : lower) + '–' + upper
}

function share(count, total, fmt) {
  const percent = 100 * count / total
  if (count > 0 && percent < .01) return '<0.01%'
  if (count < total && percent > 99.99) return '>99.99%'
  return fmt(percent) + '%'
}

function valid(timings, total) {
  const {upperSeconds: bounds, atMost} = timings || {}
  return Number.isSafeInteger(total) && total > 0 && Array.isArray(bounds) && Array.isArray(atMost) &&
    bounds.length > 0 && bounds.length === atMost.length &&
    bounds.every((bound, i) => Number.isFinite(bound) && bound > (bounds[i - 1] ?? 0) &&
      Number.isSafeInteger(atMost[i]) && atMost[i] >= (atMost[i - 1] ?? 0) && atMost[i] <= total)
}

export function processingTimes(data, {el, fmt, date, duration, small, empty, p95}) {
  const {summary, selected, at, timings, gaps} = data
  const total = summary.batches
  const scope = ['Last ' + duration(data.range / 1000), duration(summary.seconds) + ' observed']
  if (gaps) scope.push(fmt(gaps) + (gaps === 1 ? ' gap' : ' gaps'))
  const heading = el('div', 'count-scope', el('strong', '', selected || 'All pipelines'), small(scope.join(' · ')))
  const timestamp = small('Last good sample · ' + date(at))
  if (!summary.seconds) {
    return [heading, empty('Waiting for two good samples', 'A single reading cannot tell us how many batches ran in this range.', 'timer'), timestamp]
  }
  if (total === 0) {
    return [heading, empty('No batches processed', 'Try a longer time range or another pipeline.', 'timer'), timestamp]
  }
  if (!valid(timings, total)) {
    return [heading, empty('Timing counts unavailable', 'Check the histogram counts on Nomarch before comparing processing times.', 'alert'), timestamp]
  }
  const {upperSeconds, atMost} = timings
  const labels = upperSeconds.map(boundary)
  const choice = el('select', {id: 'timing-limit'}, labels.map((name, i) => new Option(name, i)))
  // Prefer a millisecond when available, otherwise start at the first
  // measured boundary above it, or the largest finite bound.
  const index = upperSeconds.findIndex(b => b >= .001)
  choice.selectedIndex = index < 0 ? labels.length - 1 : index
  const outcome = el('output', {id: 'timing-result', for: 'timing-limit', 'aria-live': 'polite'})
  const compare = el('div', 'timing-comparison',
    el('label', {for: 'timing-limit'}, 'Batches over', choice), outcome)
  const rows = [...atMost, total].map((cumulative, i) => {
    const count = cumulative - (atMost[i - 1] ?? 0)
    const bar = el('span', '')
    bar.style.width = (count * 100 / total) + '%'
    const meter = el('span', {class: 'timing-meter', 'aria-hidden': 'true'}, bar)
    return el('tr', '',
      el('th', {scope: 'row'}, band(labels[i - 1], labels[i])),
      el('td', '', el('span', 'timing-amount', meter, fmt(count))),
      el('td', '', share(count, total, fmt)))
  })
  function refresh() {
    const limit = choice.selectedIndex
    const over = total - atMost[limit]
    outcome.replaceChildren(el('strong', '', fmt(over) + ' of ' + fmt(total)), el('span', '', share(over, total, fmt)))
    rows.forEach((row, i) => {
      row.classList.toggle('over', i > limit)
      row.classList.toggle('boundary', i === limit)
    })
  }
  choice.addEventListener('change', refresh)
  refresh()
  const headingCell = name => el('th', {scope: 'col'}, name)
  const table = el('table', {class: 'timing-table', 'aria-label': 'Batches by processing time'},
    el('thead', '', el('tr', '', headingCell('Time band'), headingCell('Batches'), headingCell('Share'))),
    el('tbody', '', rows))
  table.classList.toggle('long-counts', fmt(total).length > 10)
  return [
    heading, compare, table,
    el('div', 'timing-note',
      el('strong', '', 'Estimated p95 · ' + p95(summary)),
      small('Each band includes its upper limit. Processing excludes queue wait and expiry work.')),
    timestamp,
  ]
}

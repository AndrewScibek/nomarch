import {readReports} from './reports.js'

// Match an exact set of missing steps. Never explain a different report as the example.
const examples = [
  {
    pipeline: 'tenant-onboarding', title: 'Workspace signup', icon: 'check',
    missing: ['owner-access'], seen: ['welcome-email'],
    question: 'Why can’t the owner invite a teammate?',
    next: 'The welcome email went out. Check the owner’s role in this workspace.',
  },
  {
    pipeline: 'webhook-delivery', title: 'Webhook delivery', icon: 'pulse',
    missing: ['effect-committed'],
    question: 'The webhook arrived. Where’s the ticket?',
    next: 'Look up the delivery ID in the ticket database before retrying.',
  },
  {
    pipeline: 'k8s-rollout', title: 'Release', icon: 'server',
    missing: ['route-verified'],
    question: 'Kubernetes is ready. Which build is live?',
    next: 'Compare the public route’s build ID with the release. Look up this UUID to check tests and packaging.',
  },
]

let styles
function loadStyles() {
  if (!styles) styles = new Promise((resolve, reject) => {
    const link = document.createElement('link')
    link.rel = 'stylesheet'
    link.href = '/examples.css'
    link.onload = resolve
    link.onerror = () => {
      link.remove()
      styles = null
      reject(new Error('Examples stylesheet unavailable'))
    }
    document.head.append(link)
  })
  return styles
}

async function retained(source, signal) {
  if (source.reports) return source.reports.rows
  // Connection and the pipeline tables normally need no report data.
  const request = new AbortController()
  const cancel = () => request.abort()
  signal.throwIfAborted()
  signal.addEventListener('abort', cancel, {once: true})
  const timeout = setTimeout(cancel, 9000)
  try {
    const settings = {signal: request.signal, cache: 'no-store'}
    const response = await fetch('/api/state?view=summary&range=1h', settings)
    if (!response.ok || !(await response.json()).demo) throw new Error('Demo unavailable')
    return (await readReports(response, false, null, settings)).rows
  } finally {
    clearTimeout(timeout)
    signal.removeEventListener('abort', cancel)
  }
}

function match(rows, definition, {missing, seen = []}) {
  if (!definition?.services?.length) return
  return rows.find(row => {
    if (row.pipeline !== definition.name || row.missing.length !== missing.length ||
        !missing.every(step => row.missing.includes(step))) return false
    const services = definition.services
    if (!seen.every(name => services.some((s, i) => s.name === name && row.mask.at(-i-1) === '1'))) return false
    if (row.mask.slice(2, -services.length).includes('1')) return false
    const absent = services.filter((s, i) => s.required && row.mask.at(-i-1) === '0')
    return absent.length === missing.length && absent.every(s => missing.includes(s.name))
  })
}

export async function showExamples(host, source, signal, {el, button, icon, pill, time, openReport, empty}) {
  const [rows] = await Promise.all([retained(source, signal), loadStyles()])
  signal.throwIfAborted()
  const definitions = new Map(source.data.pipelines.map(row => [row.name, row.definition]))
  const sample = el('section', {class: 'example-sample', 'aria-live': 'polite', 'aria-atomic': 'true'})
  const choices = el('select', {'aria-label': 'Choose an example'},
    examples.map(({pipeline, title}) => el('option', {value: pipeline}, title)))
  const menu = el('div', {class: 'example-menu', role: 'group', 'aria-label': 'Choose an example'})
  const scope = el('p', 'example-scope', 'Generated reports from the full demo history')

  function choose(example) {
    Array.from(menu.children).forEach((option, i) => option.setAttribute('aria-pressed', examples[i] === example))
    choices.value = example.pipeline
    const def = definitions.get(example.pipeline)
    const report = match(rows, def, example)
    if (!report) {
      sample.replaceChildren(empty('No matching demo report',
        'Pick a different example or close this window and refresh the dashboard.'))
      return
    }

    const checks = el('ul', {class: 'example-checks', 'aria-label': 'Check-ins at expiry'},
      def.services.map((service, i) => {
        const seen = report.mask.at(-i-1) === '1'
        const required = service.required
        const missed = required && !seen
        return el('li', missed ? 'absent' : seen ? '' : 'unseen', icon(seen ? 'check' : missed ? 'alert' : 'info'),
          el('code', '', service.name), !required && el('span', 'muted', 'Optional'),
          pill(seen ? 'Seen' : missed ? 'Missing' : 'Unseen', seen ? 'teal' : missed ? 'orange' : 'gray'))
      }))
    const open = button('Open loss report', () => openReport(report), 'primary', 'arrow', 'example-report')
    sample.replaceChildren(
      el('h3', '', example.question),
      el('div', 'example-evidence',
        el('div', 'example-id', el('code', '', report.pipeline), el('span', '', 'Expired ' + time(report.at))), checks),
      el('div', 'example-next', el('strong', '', 'What to check next'), el('p', '', example.next)),
      el('footer', '', el('span', 'muted', 'UUID ', el('code', '', report.id.slice(0, 8) + '…')), open))
  }

  for (const example of examples) {
    menu.append(el('button', {type: 'button', onclick: () => choose(example)},
      icon(example.icon), example.title))
  }
  choices.onchange = () => choose(examples[choices.selectedIndex])
  host.className = 'example-layout'
  host.replaceChildren(
    el('div', 'example-chooser', menu, el('label', 'example-select', choices, icon('down')), scope),
    sample)
  const pipeline = ['github-checks', 'release-candidate'].includes(source.selected) ? 'k8s-rollout' : source.selected
  choose(examples.find(item => item.pipeline === pipeline) || examples[0])
}

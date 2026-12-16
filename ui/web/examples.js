import {readReports} from './reports.js'

// Match an exact set of missing steps. Never explain a different report as the example.
const examples = [
  {
    pipeline: 'tenant-onboarding', title: 'Workspace signup', icon: 'check',
    cases: [{
      missing: ['owner-access'], seen: ['welcome-email'],
      question: 'The welcome email arrived. Why can’t the owner invite anyone?',
      next: 'Compare the workspace ID with the owner’s membership record. The mailer can succeed while the role assignment is still waiting.',
    }],
  },
  {
    pipeline: 'saas-export', title: 'Data export', icon: 'stack',
    cases: [{
      label: 'File stored', missing: ['downloadable'],
      question: 'Why does the June download still show May’s data?',
      next: 'Fetch the file through the customer’s download route. Compare its month and checksum with the object that the export worker stored.',
    }, {
      label: 'Storage unconfirmed', missing: ['stored', 'downloadable'],
      question: 'The report rendered. Did it reach storage?',
      next: 'Check the upload result and object key for this export. Both storage and download checks are missing, so start at the handoff to storage.',
    }],
  },
  {
    pipeline: 'webhook-delivery', title: 'Webhook delivery', icon: 'pulse',
    cases: [{
      missing: ['effect-committed'],
      question: 'The broker accepted the webhook. Where is the support ticket?',
      next: 'Look up the delivery ID in the ticket database. If the ticket exists, check the reporting worker before retrying the action.',
    }],
  },
  {
    pipeline: 'catalog-change', title: 'Product catalog', icon: 'find',
    cases: [{
      label: 'Search', missing: ['search-visible'],
      question: 'Why does search still show the old product title?',
      next: 'Compare the indexed revision with the published change. A delayed update may have arrived after a newer edit.',
    }, {
      label: 'Cache', missing: ['cache-invalidated'],
      question: 'Search shows the new title. Why does the product page show the old one?',
      next: 'Check which cache key the invalidation worker used. Include the storefront and language when comparing it with the page request.',
    }],
  },
  {
    pipeline: 'github-checks', title: 'GitHub Actions', icon: 'pipeline',
    cases: [{
      label: 'Python', missing: ['python-passed'],
      question: 'Rust passed. Did the Python suite run?',
      next: 'Find the Python job for this workflow attempt. Check the selected tests and whether the final reporting step ran.',
    }, {
      label: 'Rust', missing: ['rust-passed'],
      question: 'The Python tests passed. What happened to the Rust job?',
      next: 'Compare the planned jobs with the runners that picked them up. Check the build and test logs before assuming a test failed.',
    }, {
      label: 'Both suites', missing: ['rust-passed', 'python-passed'],
      question: 'The workflow started. Why did neither suite report a pass?',
      next: 'Check cancellation, shared setup and runner availability first. Two missing checks can have one upstream cause.',
    }],
  },
  {
    pipeline: 'release-candidate', title: 'Release package', icon: 'timer',
    cases: [{
      label: 'Published', missing: ['smoke-passed'],
      question: 'The package was signed and published. Can customers use it?',
      next: 'Download the published artifact and inspect its contents. A valid checksum can still describe a ZIP that lacks a required file.',
    }, {
      label: 'Publish unconfirmed', missing: ['published', 'smoke-passed'],
      question: 'The build was signed. Can a tester fetch it?',
      next: 'Check the registry for this build’s digest and the publisher’s response. A smoke test may still be waiting for the package.',
    }],
  },
  {
    pipeline: 'k8s-rollout', title: 'Kubernetes rollout', icon: 'server',
    cases: [{
      label: 'Ready', missing: ['route-verified'],
      question: 'The Deployment is ready. Which build is serving traffic?',
      next: 'Probe the route customers use and compare its version with the release. Open the report and look up its UUID to see tests and packaging.',
    }, {
      label: 'Readiness unconfirmed', missing: ['rollout-ready', 'route-verified'],
      question: 'The change was applied. Why is the new version still missing?',
      next: 'Inspect the rollout condition and the readiness checks on the new replicas. The route probe may never have started.',
    }],
  },
  {
    pipeline: 'scheduled-backup', title: 'Backup restore', icon: 'refresh',
    cases: [{
      label: 'Job completed', missing: ['restore-verified'],
      question: 'The backup job succeeded. Did the attachments survive?',
      next: 'Restore into a disposable destination. Check both the records and their attachments before relying on this backup.',
    }, {
      label: 'Job unconfirmed', missing: ['job-complete', 'restore-verified'],
      question: 'The backup was due. Did a Job run for that time?',
      next: 'Match the scheduled time to the Job history. Look for skipped or overlapping runs before investigating the restore.',
    }],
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
  const options = el('div', {class: 'example-options', role: 'group', 'aria-label': 'Compare reports'})
  const choices = el('select', {'aria-label': 'Choose an example'},
    examples.map(({pipeline, title}) => el('option', {value: pipeline}, title)))
  const menu = el('div', {class: 'example-menu', role: 'group', 'aria-label': 'Choose an example'})
  const picked = new Map()
  const scope = el('p', 'example-scope', 'All demo reports, regardless of filters.')

  function show(example, index) {
    picked.set(example, index)
    Array.from(options.children).forEach((option, i) => option.setAttribute('aria-pressed', i === index))
    const variant = example.cases[index]
    const def = definitions.get(example.pipeline)
    const report = match(rows, def, variant)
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
      el('h3', '', variant.question),
      el('div', 'example-evidence',
        el('div', 'example-id', el('code', '', report.pipeline), el('span', '', 'Expired ' + time(report.at))), checks),
      el('div', 'example-next', el('strong', '', 'What to check next'), el('p', '', variant.next)),
      el('footer', '', el('span', 'muted', 'UUID ', el('code', '', report.id.slice(0, 8) + '…')), open))
  }

  function choose(example) {
    Array.from(menu.children).forEach((option, i) => option.setAttribute('aria-pressed', examples[i] === example))
    choices.value = example.pipeline
    options.hidden = example.cases.length < 2
    options.replaceChildren(...(options.hidden ? [] : example.cases.map(({label}, i) =>
      button(label, () => show(example, i), 'example-option'))))
    show(example, picked.get(example) || 0)
  }

  for (const example of examples) {
    menu.append(el('button', {type: 'button', onclick: () => choose(example)},
      icon(example.icon), example.title, icon('right')))
  }
  choices.onchange = () => choose(examples[choices.selectedIndex])
  host.className = 'example-layout'
  host.replaceChildren(
    el('div', 'example-chooser', menu, el('label', 'example-select', choices, icon('down')), scope),
    el('div', 'example-info', options, sample))
  choose(examples.find(item => item.pipeline === source.selected) || examples[0])
}

// The event stays in the dialog and a same-origin request header. It
// never becomes part of a URL, a dashboard filter or a Grafana link.
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

export function openLookup(data, initial, {el, icon, pill, date, small, notice}) {
  const dialog = document.getElementById('lookup')
  const body = document.getElementById('lookup-body')
  const input = el('textarea', {id: 'lookup-id', rows: 1, enterkeyhint: 'search', autocomplete: 'off', autocapitalize: 'none',
    spellcheck: 'false', placeholder: 'Paste a full event UUID', 'aria-describedby': 'lookup-scope'})
  const submit = el('button', {class: 'primary', type: 'submit'}, icon('find'), 'Look up')
  const results = el('div', {class: 'lookup-results', role: 'status', 'aria-atomic': 'true'})
  const scope = data.demo ? 'Generated examples for recent demo losses. Try a UUID from k8s-rollout.' :
    'Across all pipelines in the primary log. Searches the latest 2 MiB, regardless of dashboard filters.'
  const silent = data.pipelines.some(p => p.completionLogging === false)
  const unconfirmed = data.pipelines.some(p => p.completionLogging == null && p.definition?.log_completions === false)
  const form = el('form', 'lookup-form', el('label', {for: 'lookup-id'}, 'Event UUID'), input, submit)
  let request

  function clear() {
    request?.abort()
    request = null
    input.removeAttribute('aria-invalid')
    submit.disabled = false
    results.replaceChildren()
  }

  function show({rows, limited}) {
    const source = data.demo ? 'Generated reports' : 'Reports in file order'
    const count = rows.length
    const repeated = new Set(rows.map(r => r.pipeline)).size < count
    const timeline = el('ol', {class: 'lookup-list', 'aria-label': source}, rows.map(r => {
      const name = el('strong', '', r.pipeline)
      const status = r.completed ? pill('Completed', 'teal') : pill('Incomplete', 'orange')
      const when = el('time', {datetime: new Date(r.at).toISOString(), title: new Date(r.at).toISOString()}, date(r.at))
      const mask = el('details', '', el('summary', '', 'Observed mask'), el('code', 'mask', r.mask))
      const missing = !r.completed && el('div', 'chips', small('Missing'), r.missing.map(name => pill(name, 'orange')))
      return el('li', r.completed ? 'pass' : 'miss', el('div', 'lookup-head', name, status), when, missing, mask)
    }))
    const note = data.demo ? 'Try a UUID from the demo loss reports.' :
      'A missing line can mean the stage never started, completion logging was off or the file rotated.'
    results.replaceChildren()
    if (limited) results.append(notice('Limited history. Showing up to 32 recent matches from complete lines.'))
    if (repeated) results.append(notice('A pipeline appears more than once. Check the original runs before treating these as one attempt.', 'warn'))
    if (count) {
      results.append(el('h3', '', source + ' · ' + count), timeline)
    } else {
      results.append(el('h3', '', 'No matching reports'))
    }
    if (!data.demo || !count) results.append(small(note))
    if (!data.demo && silent) {
      results.append(notice('The last server sample showed completion logging off for at least one pipeline.'))
    } else if (!data.demo && unconfirmed) {
      results.append(notice('The file turns off completion logging for at least one pipeline. The server did not confirm that setting.'))
    }
  }

  async function search() {
    clear()
    const id = input.value.trim()
    if (!uuid.test(id)) {
      input.setAttribute('aria-invalid', 'true')
      results.append(notice('Enter one full UUID, including hyphens.', 'warn'))
      input.focus()
      return
    }
    input.value = id.toLowerCase()
    const current = new AbortController()
    request = current
    submit.disabled = true
    results.append(small('Looking for matching reports…'))
    const timeout = setTimeout(() => current.abort(), 9000)
    try {
      const res = await fetch('/api/lookup', {cache: 'no-store', signal: current.signal,
        headers: {'X-Nomarch-Event': input.value}})
      if (current !== request) return
      if (!res.ok) {
        results.replaceChildren(notice(res.status === 429 ? 'Another lookup is running. Try again in a moment.' :
          'The primary log is unavailable. Check Connection and try again after the next sample.', 'warn'))
        return
      }
      const response = await res.json()
      if (current === request) show(response)
    } catch {
      if (current === request) results.replaceChildren(notice('Lookup failed. Check the dashboard connection and try again.', 'warn'))
    } finally {
      clearTimeout(timeout)
      if (current === request) {
        request = null
        submit.disabled = false
      }
    }
  }

  input.value = uuid.test(initial.trim()) ? initial.trim() : ''
  input.oninput = clear
  input.onkeydown = event => {
    if (event.key === 'Enter' && !event.isComposing) {
      event.preventDefault()
      if (!submit.disabled) form.requestSubmit()
    }
  }
  form.onsubmit = event => {
    event.preventDefault()
    search()
  }
  body.replaceChildren(el('p', {id: 'lookup-scope', class: 'muted'}, scope), form, results)
  dialog.addEventListener('close', clear, {once: true})
  dialog.showModal()
  dialog.scrollTop = 0
  input.focus()
  if (uuid.test(initial.trim())) search()
}

'use strict'

const el = id => document.getElementById(id)
const screens = ['stage', 'lobby']
const pause = ms => new Promise(resolve => setTimeout(resolve, ms))

async function request(path, data, signal) {
  const options = data ? {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)
  } : {}
  const response = await fetch('/api/' + path, {...options, cache: 'no-store', signal})
  const body = await response.json()
  if (!response.ok) throw new Error(body.error || 'Local request failed.')
  return body
}

function render(screen, snapshot, guarded) {
  const revision = el(screen + '-revision')
  if (guarded && Number(revision.textContent) > snapshot.revision) return
  el(screen).dataset.id = snapshot.id || ''
  revision.textContent = snapshot.revision
  el(screen + '-room').textContent = snapshot.room
}

async function receive(id, screen) {
  const reply = await request('snapshot', {id})
  render(screen, reply, false)
  await request('observe', {
    id, screen, check: 'received', observedId: reply.id, revision: reply.revision, room: reply.room
  })
}

function confirmDisplay(id, screen) {
  // Read the screen after both callbacks, independently of the saved response.
  return request('observe', {
    id, screen, check: 'current', observedId: el(screen).dataset.id,
    revision: Number(el(screen + '-revision').textContent), room: el(screen + '-room').textContent
  })
}

function showStatus(message, error = false) {
  el('status').classList.toggle('error', error)
  el('status').textContent = message
}

function busy(value) {
  el('reproduce').disabled = el('repair').disabled = value
}

function showResult(name, result) {
  const field = el(name)
  field.className = result ? (result.completed ? 'ok' : 'loss') : ''
  field.textContent = !result ? 'Waiting' : result.completed ? 'Completed' : 'Missing ' + result.missing.join(', ')
}

function showReports(id, {rows, limited, busy: readerBusy}) {
  if (readerBusy) return false
  if (limited) throw new Error('The dashboard only has part of the log. Start another run.')
  const delivery = rows.find(r => r.id === id && r.pipeline === 'room-delivery')
  const display = rows.find(r => r.id === id && r.pipeline === 'room-display')
  showResult('delivery', delivery)
  showResult('display', display)
  if (!delivery || !display) return false
  if (delivery.completed && display.completed) {
    showStatus('Both screens received the update and kept Studio B. Both pipelines completed for this UUID.')
  } else if (delivery.completed && display.missing?.join() === 'lobby-current') {
    showStatus('Delivery succeeded. Only the display check caught the lobby pointing to Studio A.')
  } else {
    showStatus('Check the missing names in the dashboard for this UUID.')
  }
  return true
}

async function readReports(id) {
  const deadline = performance.now() + 12000
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 12000)
  try {
    while (performance.now() < deadline) {
      const reply = await request('results', {id}, controller.signal)
      if (showReports(id, reply)) return
      await pause(Math.min(350, Math.max(0, deadline - performance.now())))
    }
  } catch (error) {
    if (!controller.signal.aborted) throw error
  } finally {
    clearTimeout(timer)
  }
  throw new Error('Two reports have not arrived. Check the dashboard and run the example again.')
}

async function publish(guarded) {
  busy(true)
  el('event').textContent = ''
  showResult('delivery')
  showResult('display')
  try {
    // Hold the old lobby callback until the newer request has finished.
    const previous = await request('previous')
    for (const screen of screens) render(screen, previous, false)
    showStatus('Starting a new publication from Studio A.')
    await pause(350)
    const {id} = await request('publish', {})
    el('event').textContent = id
    await Promise.all(screens.map(screen => receive(id, screen)))
    showStatus('Both clients received Studio B. The lobby still has an earlier reply to process.')
    await pause(1050)
    render('lobby', previous, guarded)
    await new Promise(resolve => requestAnimationFrame(resolve))
    const [, lobby] = await Promise.all(screens.map(screen => confirmDisplay(id, screen)))
    showStatus(lobby.matched ? 'The lobby ignored revision 41. Checking Nomarch’s log.'
      : 'The older reply put Studio A back on the lobby screen. Waiting for the five-second deadline.')
    await readReports(id)
  } catch (error) {
    showStatus(error.message, true)
  } finally {
    busy(false)
  }
}

el('reproduce').onclick = () => publish(false)
el('repair').onclick = () => publish(true)
request('previous').then(previous => {
  for (const screen of screens) render(screen, previous, false)
  el('dashboard').href = previous.dashboard
  el('dashboard').hidden = false
  showStatus('Try “Apply both replies” first. Then repeat the change with the revision check.')
  busy(false)
}).catch(error => showStatus(error.message, true))

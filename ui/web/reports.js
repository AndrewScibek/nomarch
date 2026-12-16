const versionHeader = 'Nomarch-Report-Version'
const maxDate = 8640000000000000 // milliseconds supported by JavaScript Date
let sequence = 0

function validDetails(row) {
  return Number.isSafeInteger(row?.at) && Math.abs(row.at) <= maxDate &&
    typeof row.mask === 'string' && /^0b[01]{32}$/.test(row.mask) &&
    Array.isArray(row.missing) && row.missing.length > 0 &&
    row.missing.every(name => typeof name === 'string' && name.trim())
}

function validRow(row) {
  if (!validDetails(row) || typeof row.id !== 'string' || !row.id ||
      typeof row.pipeline !== 'string' || !row.pipeline.trim()) return false
  const m = row.match
  if (m == null) return true
  return Number.isSafeInteger(m.primary) && m.primary > 0 && Number.isSafeInteger(m.other) && m.other > 0 &&
    (m.primary !== 1 || m.other !== 1 || validDetails(m))
}

// A full response can update the comparison on a row that already
// has focus. Match the primary fields, including the missing workers in
// case two lines share their millisecond, pipeline and UUID.
function identify(rows, previous) {
  const identity = r => JSON.stringify([r.at, r.id, r.pipeline, r.mask, r.missing])
  const keys = new Map()
  for (let i = previous.length - 1; i >= 0; i--) {
    const key = identity(previous[i])
    if (!keys.has(key)) keys.set(key, [])
    keys.get(key).push(previous[i].rowKey)
  }
  for (const r of rows) {
    const known = keys.size && keys.get(identity(r))?.pop()
    r.rowKey = known || 'loss-' + ++sequence
  }
}

function merge(payload, previous, after) {
  const full = Array.isArray(payload)
  const rows = full ? payload : payload?.rows
  if (!Array.isArray(rows) || !rows.every(validRow)) throw new Error('Invalid reports')
  if (full) {
    identify(rows, previous)
    return rows
  }
  const {keep} = payload
  if (!after || !rows.length || !Number.isInteger(keep) || keep < 1 || keep > previous.length) {
    throw new Error('Invalid report update')
  }
  // Previously seen objects keep their keys, even for exact duplicates.
  identify(rows, [])
  return rows.concat(previous.slice(0, keep))
}

export async function readReports(state, comparing, previous, settings) {
  const version = state.headers.get(versionHeader)
  if (version && version === previous?.version) return previous
  const after = version && !comparing && previous?.version
  const headers = after ? {'Nomarch-Report-After': after} : {}
  const response = await fetch('/api/reports', {...settings, headers})
  if (!response.ok) throw new Error('Reports unavailable')
  const payload = await response.json()
  settings.signal.throwIfAborted()
  // A collection can finish between the two requests. Only the report
  // response identifies the version of the rows we actually received.
  return {rows: merge(payload, previous?.rows || [], after), version: response.headers.get(versionHeader)}
}

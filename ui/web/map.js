// The bit number always comes from the config array, even if a service
// appears earlier in the drawing. Names are data, never selectors or HTML.
function nodesFor(services) {
  const nodes = services.map((service, bit) => ({...service, bit, before: [], after: []}))
  const byName = new Map(nodes.map(node => [node.name, node]))
  for (const from of nodes) {
    for (const name of new Set(from.children)) {
      const to = byName.get(name)
      if (!to) continue
      from.after.push(to)
      to.before.push(from)
    }
  }
  return nodes
}

// One arrow between groups means every node on the left names every
// node on the right. Draw an overview only if it can represent each edge
// exactly. For cycles, uneven branches or larger graphs, show one hop in
// each direction. This also bounds the layout for a 32-service config.
function overview(nodes) {
  const groups = []
  const visited = new Set()
  let tier = nodes.filter(node => !node.before.length)
  while (tier.length) {
    if (groups.length >= 4 || tier.length > 4) return null
    const next = tier[0].after
    for (const node of tier) {
      if (visited.has(node) || node.after.length !== next.length ||
          !node.after.every(child => next.includes(child))) return null
      visited.add(node)
    }
    if (next.some(child => child.before.length !== tier.length)) return null
    groups.push(tier)
    tier = next
  }
  return visited.size === nodes.length ? groups : null
}

export function serviceMap(def, report, el, icon) {
  const nodes = nodesFor(def.services)
  const all = overview(nodes)
  const select = el('select', {'aria-label': 'Map focus'},
    all && new Option('Full map', 'all'),
    nodes.map(node => new Option('Bit ' + node.bit + ' · ' + node.name, node.bit)))
  if (!all && report) {
    const missing = nodes.find(node => report.missing.includes(node.name))
    if (missing) select.value = String(missing.bit)
  }
  const body = el('div', {'aria-live': 'polite', class: 'map-drawing'})

  function service(node, focus) {
    const seen = report?.mask.at(-node.bit - 1) === '1'
    const status = seen ? 'Seen' : node.required ? 'Missing' : 'Unseen'
    const tone = seen ? 'teal' : node.required ? 'orange' : 'gray'
    const attributes = {class: 'map-node' + (node === focus ? ' focused' : '')}
    if (node !== focus) {
      attributes.type = 'button'
      attributes.title = 'Show links for ' + node.name
      attributes.onclick = () => {
        select.value = String(node.bit)
        draw()
        body.closest('dialog').scrollTop = 0
        select.focus({preventScroll: true})
      }
    }
    return el(node === focus ? 'div' : 'button', attributes,
      el('span', 'muted', 'Bit ' + node.bit + ' · ' + (node.required ? 'Required' : 'Optional')),
      el('strong', '', node.name),
      node.after.includes(node) && el('span', 'muted', 'Links to itself'),
      report && el('span', 'pill ' + tone, status))
  }

  function draw() {
    const focus = select.value === 'all' ? null : nodes[Number(select.value)]
    const others = node => node !== focus
    const groups = focus ? [focus.before.filter(others), [focus], focus.after.filter(others)] : all
    const labels = focus ? ['Parents', 'Selected service', 'Children'] : []
    const flow = el('div', 'map-flow')
    for (const [i, group] of groups.entries()) {
      if (!group.length) continue
      if (flow.childElementCount) flow.append(el('div', 'map-edge', icon('arrow')))
      const label = labels[i] || (group.length > 1 ? group.length + ' services' : '')
      flow.append(el('div', 'map-group', label && el('span', 'map-label', label),
        group.map(node => service(node, focus))))
    }
    const hint = focus && !groups[0].length && !groups[2].length
      ? 'This service has no links to other services.'
      : focus ? 'Showing direct links only. Select another service to follow its links.'
        : 'Select a service to inspect its direct links.'
    body.replaceChildren(flow, el('p', 'muted', hint))
  }
  select.onchange = draw
  draw()
  return el('div', 'map-inner',
    el('div', 'map-action', el('h3', '', def.name),
      el('label', 'select', icon('pipeline'), select, icon('down'))),
    report && el('div', 'id-line', el('code', '', report.id), el('span', 'muted', 'At expiry')),
    body,
    el('p', 'muted map-note', 'Arrows show links in the loaded configuration. Check-ins can arrive in any order.',
      report && ' Verify that the service order matched when the event expired.'))
}

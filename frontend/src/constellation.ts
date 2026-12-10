export interface StarPoint { id: string; category: string; value: number; event_id: number }
export interface StarLink { source: string; target: string }
type Point = { x: number; y: number }

export function constellation(nodes: StarPoint[], links: StarLink[]) {
  const positions = new Map<string, Point>()
  const neighbor = new Map<string, Set<string>>(nodes.map(n => [n.id, new Set()]))
  for (const { source, target } of links) {
    neighbor.get(source)?.add(target)
    neighbor.get(target)?.add(source)
  }

  const islands: string[][] = []
  const seen = new Set<string>()
  for (const { id } of nodes) {
    if (seen.has(id) || !neighbor.get(id)?.size) continue
    const queue = [id]
    seen.add(id)
    for (const point of queue) {
      for (const other of neighbor.get(point) || []) {
        if (!neighbor.has(other) || seen.has(other)) continue
        seen.add(other)
        queue.push(other)
      }
    }
    islands.push(queue)
  }

  // Place connected components apart; reserve separate space for every independent event.
  const cols = Math.min(4, Math.ceil(Math.sqrt(islands.length * 1.35))) || 1
  const rows = Math.ceil(islands.length / cols)
  const deckWidth = 760
  const deckHeight = Math.max(110, rows * 132)
  const cellW = deckWidth / cols
  const cellH = deckHeight / (rows || 1)
  islands.forEach((island, i) => {
    const currentRow = Math.floor(i / cols)
    const inRow = Math.min(cols, islands.length - currentRow * cols)
    const x = (i % cols - (inRow - 1) / 2) * cellW
    const y = (currentRow - (rows - 1) / 2) * cellH
    if (island.length <= 2) {
      island.forEach((id, j) => positions.set(id, { x: x + (j - 0.5) * Math.min(128, cellW * 0.56), y }))
      return
    }
    island.sort((a, b) => neighbor.get(b)!.size - neighbor.get(a)!.size || a.localeCompare(b))
    island.forEach((id, j) => {
      const angle = (j - 1) * 2 * Math.PI / (island.length - 1)
      positions.set(id, { x: x + (j ? Math.cos(angle) * cellW * 0.32 : 0), y: y + (j ? Math.sin(angle) * cellH * 0.37 : 0) })
    })
  })

  const loose = nodes.filter(n => !seen.has(n.id))
    .sort((a,b)=>a.category.localeCompare(b.category)||b.value-a.value||a.event_id-b.event_id)
  let cursor = 0
  for (let ring = 0; cursor < loose.length; ring++) {
    const capacity = rows ? 23 + 11 * ring : ring === 0 ? 1 : 15 * ring
    const remaining = loose.length - cursor
    const count = remaining <= capacity + 5 && (rows || ring > 0) ? remaining : Math.min(capacity, remaining)
    const radiusX = rows ? 410 + 72 * ring : ring * 122
    const radiusY = rows ? deckHeight / 2 + 77 + 57 * ring : ring * 88
    for (let i = 0; i < count; i++) {
      const node = loose[cursor + i]
      const offset = ((node.event_id * 47) % 23 - 11) / 11 * 0.14 / count
      const angle = 2 * Math.PI * (i / count + offset) + ring * 0.19
      positions.set(node.id, { x: Math.cos(angle) * radiusX, y: Math.sin(angle) * radiusY })
    }
    cursor += count
  }
  return positions
}

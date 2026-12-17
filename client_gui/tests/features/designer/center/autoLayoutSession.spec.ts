/** Directional layout in the Center session: one Undo / Redo entry, persistence and the card sizes the Canvas measured. */
import { describe, expect, it } from 'vitest'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { facingSide } from '@/features/designer/center/canvas/edgeGeometry'
import { createDesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import { LAYOUT_SAVE_DELAY_MS } from '@/features/designer/center/layoutSaveQueue'
import type { FlowGraph, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import type { FlowGraphSource, FlowLayoutChange } from '@/features/designer/center/graph/flowGraphSource'

const BRANCH = ['R', 'NA', 'NB', 'TA', 'TB', 'Z', 'P']
const BRANCH_EDGES: Array<[string, string]> = [['R', 'NA'], ['R', 'NB'], ['NA', 'TA'], ['NB', 'TB'], ['TA', 'Z'], ['TB', 'Z']]
// An unmeasured card is 176 x 108 (lane 108 + 48 = 156; a stage 108 + 84 = 192 where no line asks for more).
const LAID_H = { R: [0, 78], NA: [260, 0], NB: [260, 156], TA: [520, 0], TB: [520, 156], Z: [780, 78], P: [0, 372] }
const LAID_V = { R: [0, 0], NA: [0, 228], NB: [224, 228], TA: [0, 420], TB: [224, 420], Z: [0, 648], P: [508, 0] }

function node(id: string, [x, y]: [number, number]): FlowGraphNode {
  const root = id === 'R'
  return {
    id, kind: root ? 'requirement' : 'task', title: id, x, y, movable: true,
    definition: { nodeType: 'document', docType: root ? 'R' : 'T', paletteItemId: null, label: id, assignee: null },
  }
}

/** A Flow of the branch -> merge shape whose cards the server keeps where the layout saves put them. */
async function open() {
  const clock = fakeClock()
  const initial = new Map(BRANCH.map((id, i) => [id, [1000 + 50 * i, 900 - 30 * i] as [number, number]]))
  const server = new Map(initial)
  const source: FlowGraphSource = {
    isSample: false,
    loadGraph: async (_projectId, flowId) => ({
      flowId,
      projection: 'graph',
      nodes: BRANCH.map((id) => node(id, server.get(id)!)),
      edges: BRANCH_EDGES.map(([from, to], i) => ({ id: `e${i}`, source: from, target: to, edgeClass: 'execution' })),
      draft: null,
    }) satisfies FlowGraph,
    saveLayout: async (_projectId, _flowId, change: FlowLayoutChange) => {
      for (const p of change.positions) server.set(p.nodeId, [p.x, p.y])
      return { ignoredNodeIds: [] }
    },
  }
  const center = createDesignerCenterSession({ source })
  center.setProject('p')
  center.openFlow({ projectId: 'p', flowId: 'f1', flowName: 'Flow One' })
  await settle(3)
  const graph = () => {
    const load = center.state.graphs.f1
    if (load?.status !== 'ready') throw new Error('not ready')
    return load.graph
  }
  const sides = (sizes: Record<string, { width: number; height: number }> = {}) => {
    const g = graph()
    const rect = (id: string) => ({ ...g.nodes.find((n) => n.id === id)!, width: 176, height: 108, ...sizes[id] })
    return g.edges.map((e) => `${facingSide(rect(e.source), rect(e.target))}`)
  }
  return {
    center,
    sides,
    positions: () => Object.fromEntries(graph().nodes.map((n) => [n.id, [n.x, n.y]])),
    canUndo: () => center.state.edits.f1?.canUndo ?? false,
    initialPositions: () => Object.fromEntries([...initial].map(([id, at]) => [id, [...at]])),
    serverPositions: () => Object.fromEntries([...server].map(([id, at]) => [id, [...at]])),
    /** Let the layout saves that are due go out and the answers come back. */
    flush: async () => {
      await clock.advance(LAYOUT_SAVE_DELAY_MS)
      await settle(3)
    },
  }
}

describe('directional auto layout in the session', () => {
  it.each([
    ['horizontal', LAID_H, 'right'],
    ['vertical', LAID_V, 'bottom'],
  ] as const)('%s: one Auto align is one undo entry; redo and a read give the same positions and sides', async (dir, laid, side) => {
    const s = await open()
    expect(s.center.autoLayout('f1', dir)).toBe(true)
    expect(s.positions()).toEqual(laid)
    expect(s.sides().every((x) => x === side)).toBe(true)
    expect(s.center.undoEdit('f1')).toBe(true)
    expect(s.positions()).toEqual(s.initialPositions())
    expect(s.canUndo()).toBe(false)
    expect(s.center.redoEdit('f1')).toBe(true)
    expect(s.positions()).toEqual(laid)
    expect(s.sides().every((x) => x === side)).toBe(true)
    await s.flush()
    expect(s.serverPositions()).toEqual(laid)
    s.center.refreshFlow('f1')
    await s.flush()
    expect(s.positions()).toEqual(laid)
    expect(s.sides().every((x) => x === side)).toBe(true)
    // The same direction again: nothing to move, no entry.
    expect(s.center.autoLayout('f1', dir)).toBe(false)
  })

  it('uses the card sizes the Canvas measured (a taller card)', async () => {
    const s = await open()
    s.center.recordNodeSizes('f1', { NA: { width: 176, height: 300 } })
    expect(s.center.activeNodeSizes.value).toEqual({ NA: { width: 176, height: 300 } })
    expect(s.center.autoLayout('f1', 'horizontal')).toBe(true)
    // The tall card widens the lane; the fork and join center on their neighbours.
    expect(s.positions()).toMatchObject({ R: [0, 222], NA: [260, 0], NB: [260, 348], TA: [520, 0], TB: [520, 348], Z: [780, 174], P: [0, 564] })
    // Edge anchors remain geometry-driven: the two branches approach the join from above and below.
    expect(s.sides({ NA: { width: 176, height: 300 } })).toEqual(['right', 'right', 'right', 'right', 'bottom', 'top'])
  })
})

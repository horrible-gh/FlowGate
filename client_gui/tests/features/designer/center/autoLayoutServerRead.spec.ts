/**
 * Auto-layout from the server's own Canvas responses to the server's own coordinates, on the real read path: the project
 * store's Canvas loader (with `collapse=conversation`, as every Designer read asks) -> the server Graph source -> the Center
 * session -> autoLayout. The server answers SERVER_CANVAS for the query it gets, and the v0.1 document read with the Flow's documents.
 *
 * With no saved layout the server's read shows its auto placement, so after the shown cards are moved away, auto-layout must
 * bring each back where the rule puts it: a lone v0.1 root or a lone slot on the chain at (0, 0), the documents the read left out
 * keeping their place in the order, a root that replaced older root documents found through their supersede chain.
 */
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, describe, expect, it } from 'vitest'
import { settle } from '@testkit/time/settle'
import { SERVER_CANVAS, canvasReadCollapses, documentReads, serveServerCanvas, wholeReads } from '@testkit/seed/features/designer/serverCanvasFlows'
import { documentRead } from '@/features/document'
import { useProjectStore } from '@/features/project'
import { createDesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import { createServerFlowGraphSource } from '@/features/designer/center/graph/serverFlowGraphSource'

const sessions: Array<ReturnType<typeof createDesignerCenterSession>> = []

afterEach(() => {
  while (sessions.length) sessions.pop()!.dispose()
})

async function openSession(flowId: string) {
  setActivePinia(createPinia())
  const store = useProjectStore()
  // The project store's own Canvas loader / saver (the Shell passes the whole store and documentRead).
  const source = createServerFlowGraphSource(
    { loadFlowCanvas: store.loadFlowCanvas, saveFlowCanvasLayout: store.saveFlowCanvasLayout },
    documentRead,
  )
  const center = createDesignerCenterSession({ source })
  sessions.push(center)
  center.setProject('p')
  center.openFlow({ projectId: 'p', flowId, flowName: flowId })
  await settle(3)
  const shown = () => {
    const load = center.state.graphs[flowId]
    if (load?.status !== 'ready') throw new Error('not ready')
    return load.graph as FlowGraph
  }
  const positions = () => Object.fromEntries(shown().nodes.map((node) => [node.id, [node.x, node.y]]))
  /** Every shown card somewhere else (one undo entry), so auto-layout has to place each again. */
  const scatter = () =>
    center.moveNodes(flowId, shown().nodes.map((node, i) => ({ nodeId: node.id, x: 2000 + 300 * i, y: 1500 + 40 * i })))
  return { center, shown, positions, scatter }
}

/** The server's position of every card the collapsed read shows (its read without collapse, same layout). */
function serverPositions(flowId: string) {
  const flow = SERVER_CANVAS[flowId]
  const shown = new Set(flow.collapsed.nodes.map((node: any) => node.node_key))
  return Object.fromEntries(
    flow.whole.nodes.filter((node: any) => shown.has(node.node_key)).map((node: any) => [node.node_key, [node.position.x, node.position.y]]),
  )
}

describe('Directional auto layout on the real Canvas read path', () => {
  it('the fixture is the server read: collapse hid the conversations only after placing every card', () => {
    for (const [flowId, flow] of Object.entries(SERVER_CANVAS)) {
      const whole = Object.fromEntries(flow.whole.nodes.map((node: any) => [node.node_key, node.position]))
      for (const node of flow.collapsed.nodes) expect(node.position, flowId).toEqual(whole[node.node_key])
    }
    expect(SERVER_CANVAS['p.ui.0013'].collapsed.collapsed.hidden_counts).toEqual({ conversation: 1 })
  })

  // The explicit auto-layout is no longer the server's own placement: the read and the server's input (the whole Flow,
  // the supersede chain) stay the same; the last column is where horizontal auto-align puts the shown cards (the chain first,
  // the documents in one row below it, a hidden document keeping its slot and its real place as an obstacle).
  // The directional layout uses a 108-point fallback card height plus 108-point band gap; vertical steps are 108 + 84.
  it.each([
    ['p.ui.0011', 'a v0.1 root with no slot is the chain: (0, 0), its documents below, D past the hidden conversation', 1, [],
      { 'doc:p.ui.0011.0001-R': [0, 0], 'doc:p.ui.0011.0002-NR': [0, 216], 'doc:p.ui.0011.0004-D': [780, 216] }],
    ['p.ui.0012', 'a lone slot (root cancelled) is the chain: (0, 0)', 0, [],
      { slot_21: [0, 0], 'doc:p.ui.0012.0002-D': [0, 216] }],
    ['p.ui.0013', 'documents R, CH, D with CH hidden: R (0, 0), D (520, 0)', 1, [],
      { 'doc:p.ui.0013.0001-R': [0, 0], 'doc:p.ui.0013.0003-D': [520, 0] }],
    ['p.ui.0014', 'a root replaced twice: found through the supersede chain, (0, 0)', 1,
      ['p.ui.0014.0001-R', 'p.ui.0014.0002-R', 'p.ui.0014.0005-R'],
      { 'doc:p.ui.0014.0005-R': [0, 0], 'doc:p.ui.0014.0003-D': [0, 216], 'doc:p.ui.0014.0004-D': [260, 216] }],
    ['p.ui.0015', 'a cancelled root: the first document that replaced another stays a document', 1, ['p.ui.0015.0001-R'],
      { 'doc:p.ui.0015.0003-D': [0, 0], 'doc:p.ui.0015.0004-NR': [260, 0] }],
    ['p.ui.0016', 'root + two slots, two conversations hidden between the documents', 1, [],
      { 'doc:p.ui.0016.0001-R': [0, 0], slot_61: [260, 0], slot_62: [520, 0], 'doc:p.ui.0016.0005-TR': [780, 216], 'doc:p.ui.0016.0006-NR': [1040, 216] }],
  ] as const)('%s: %s', async (flowId, _title, whole, documents, laidOut) => {
    serveServerCanvas()
    const { center, positions, scatter } = await openSession(flowId)
    const server = serverPositions(flowId)
    expect(positions()).toEqual(server)
    expect(canvasReadCollapses()).toEqual(['conversation'])
    expect(scatter()).toBe(true)
    expect(positions()).not.toEqual(server)
    expect(await center.autoLayout(flowId, 'horizontal')).toBe(true)
    expect(positions()).toEqual(laidOut)
    expect(wholeReads()).toBe(whole)
    expect(documentReads()).toEqual(documents)
    // One Undo takes the auto-layout back.
    expect(center.undoEdit(flowId)).toBe(true)
    expect(positions()).not.toEqual(laidOut)
  })

  it('the reviewer case in numbers: R (0, 0) and D (520, 0) beside the hidden CH, horizontal; R (0, 0) and D (0, 384) vertical', async () => {
    serveServerCanvas()
    const { center, positions, scatter } = await openSession('p.ui.0013')
    scatter()
    await center.autoLayout('p.ui.0013', 'horizontal')
    expect(positions()).toEqual({ 'doc:p.ui.0013.0001-R': [0, 0], 'doc:p.ui.0013.0003-D': [520, 0] })
    await center.autoLayout('p.ui.0013', 'vertical')
    expect(positions()).toEqual({ 'doc:p.ui.0013.0001-R': [0, 0], 'doc:p.ui.0013.0003-D': [0, 384] })
  })

  it('a shown Graph that leaves nothing out is laid out at once, with no further read', async () => {
    serveServerCanvas()
    const { center, positions, scatter } = await openSession('p.ui.0012')
    scatter()
    expect(center.autoLayout('p.ui.0012', 'horizontal')).toBe(true)
    expect(positions()).toEqual({ slot_21: [0, 0], 'doc:p.ui.0012.0002-D': [0, 216] })
    expect(wholeReads()).toBe(0)
  })

  it('only the latest Auto layout of a Flow moves the cards; a failed whole read moves nothing', async () => {
    const { fail } = serveServerCanvas()
    const { center, positions, scatter } = await openSession('p.ui.0013')
    scatter()
    const before = positions()
    const wide = center.autoLayout('p.ui.0013', 'vertical')
    const normal = center.autoLayout('p.ui.0013', 'horizontal')
    expect(await wide).toBe(false)
    expect(await normal).toBe(true)
    expect(positions()).toEqual({ 'doc:p.ui.0013.0001-R': [0, 0], 'doc:p.ui.0013.0003-D': [520, 0] })
    center.undoEdit('p.ui.0013')
    expect(positions()).toEqual(before)
    fail.whole = true
    expect(await center.autoLayout('p.ui.0013', 'horizontal')).toBe(false)
    expect(positions()).toEqual(before)
  })
})

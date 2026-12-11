import { beforeEach, describe, expect, it } from 'vitest'
import { settle } from '@testkit/time/settle'
import { holdCard, shownAt as shownAtOf } from '@testkit/seed/features/designer/center/canvas/vueFlowHandle'
import { dataTransfer } from '@testkit/seed/features/designer/center/centerSessionFake'
import { measuredCanvas, mountCanvasScreen, type CanvasScreen } from '@testkit/seed/features/designer/center/canvasScreen'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftContent, FlowLayoutChange } from '@/features/designer/center/graph/flowGraphSource'
import { paletteNodeSpec, readPaletteDragData } from '@/features/palette/paletteCatalog'

// A card held in a drag stays under the pointer while the Graph is drawn again. The draft save of a placed card goes out
// after the drop; its answer renames the card (`tmp_...` to the server key) and the Canvas hands Vue Flow the whole Graph
// again. jsdom replays no d3 drag, so a drag is the own `nodeDragStart`, `nodeDrag` and `nodeDragStop` of Vue Flow with
// the held card where Vue Flow puts it.
const FLOW = 'f1'
const def = (nodeType: string, docType: string | null, label: string) => ({ nodeType, docType, paletteItemId: null, label, assignee: null })

function draftGraph(): FlowGraph {
  return {
    flowId: FLOW,
    ownership: 'unassigned',
    viewport: { x: 0, y: 0, zoom: 1 },
    nodes: [
      { id: 'gn_a', kind: 'requirement', title: '요구', state: 'draft', x: 0, y: 0, movable: true, structureEditable: true, definition: def('document', 'R', '요구') },
      { id: 'gn_b', kind: 'design', title: '설계', state: 'draft', x: 260, y: 0, movable: true, structureEditable: true, definition: def('document', 'D', '설계') },
    ],
    edges: [],
    draft: { version: 2, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null },
    viewMode: 'draft',
  }
}

let canvasScreen: CanvasScreen
let drafts: FlowDraftContent[]
let layouts: FlowLayoutChange[]
/** Answers the draft save waiting now: every new card gets its server key `gn_t`. */
let answerSave: () => void

async function mountCenter() {
  canvasScreen = await mountCanvasScreen({
    graph: draftGraph(),
    session: {
      readDrop: (transfer) => {
        const definition = readPaletteDragData(transfer)
        return definition ? paletteNodeSpec(definition) : null
      },
    },
    source: {
      saveLayout: async (_p, _f, change) => {
        layouts.push(change)
        return { ignoredNodeIds: [] }
      },
      saveDraft: (_p, _f, version, content) => new Promise((resolve) => {
        drafts.push(content)
        answerSave = () => resolve({ version: version + 1, keyMap: Object.fromEntries(content.nodes.filter((n) => n.isNew).map((n) => [n.key, 'gn_t'])) })
      }),
    },
  })
}

/** Places an implementation card from the Palette at (x, y); returns its `tmp_` id. */
async function placeCard(x: number, y: number): Promise<string> {
  expect(canvasScreen.center.dropOnCanvas(FLOW, dataTransfer('task') as unknown as DataTransfer, x, y)).toBe(true)
  await settle(4)
  const id = shownGraph().nodes.at(-1)!.id
  expect(id.startsWith('tmp_')).toBe(true)
  return id
}

function shownGraph(): FlowGraph {
  const load = canvasScreen.center.state.graphs[FLOW]
  if (load?.status !== 'ready') throw new Error('Graph not ready')
  return load.graph
}

const graphNode = (id: string) => shownGraph().nodes.find((node) => node.id === id)
const shownAt = (id: string) => shownAtOf(FLOW, id)
const hold = (id: string) => holdCard(FLOW, id)

/** The last stored position of a node (the layout saves, in order). */
function storedAt(nodeId: string) {
  const positions = layouts.flatMap((change) => change.positions).filter((p) => p.nodeId === nodeId)
  const last = positions.at(-1)
  return last ? { x: last.x, y: last.y } : null
}

beforeEach(() => {
  measuredCanvas()
  drafts = []
  layouts = []
  answerSave = () => {}
})

describe('a card held in a drag while the Graph is drawn again', () => {
  it('keeps a card placed and grabbed at once under the pointer when its save answers, and saves it where it is dropped', async () => {
    await mountCenter()
    const tmp = await placeCard(300, 200)
    const held = hold(tmp)
    await held.moveTo(420, 260)
    await settle(6)
    expect(drafts).toHaveLength(1) // the save of the placed card went out while it is held

    answerSave()
    await settle(4)
    // The Graph knows the card by its server key now; the card is still where the pointer holds it.
    expect(graphNode('gn_t')).toBeTruthy()
    expect(graphNode(tmp)).toBeUndefined()
    expect(shownAt(tmp)).toEqual({ x: 420, y: 260 })

    await held.moveTo(520, 300)
    expect(shownAt(tmp)).toEqual({ x: 520, y: 300 })
    await held.drop()

    expect(graphNode('gn_t')).toMatchObject({ x: 520, y: 300 })
    expect(shownAt('gn_t')).toEqual({ x: 520, y: 300 })
    expect(shownAt(tmp)).toBeNull()
    await settle(6)
    expect(storedAt('gn_t')).toEqual({ x: 520, y: 300 })
    expect(layouts.flatMap((change) => change.positions).some((p) => p.nodeId.startsWith('tmp_'))).toBe(false)
  })

  it('leaves the card where it was let go when it is let go without moving after the save answered', async () => {
    await mountCenter()
    const tmp = await placeCard(300, 200)
    const held = hold(tmp)
    await held.moveTo(440, 120)
    await settle(6)
    answerSave()
    await settle(4)
    await held.drop()

    expect(graphNode('gn_t')).toMatchObject({ x: 440, y: 120 })
    expect(shownAt('gn_t')).toEqual({ x: 440, y: 120 })
    await settle(6)
    expect(storedAt('gn_t')).toEqual({ x: 440, y: 120 })
  })

  it('keeps a card already on the Canvas under the pointer when it is held while the save of another card answers', async () => {
    await mountCenter()
    await placeCard(300, 200)
    const held = hold('gn_b')
    await held.moveTo(500, 420)
    await settle(6)
    answerSave()
    await settle(4)
    expect(graphNode('gn_t')).toBeTruthy()
    expect(shownAt('gn_b')).toEqual({ x: 500, y: 420 })

    await held.drop() // no move after the Graph was drawn again
    expect(graphNode('gn_b')).toMatchObject({ x: 500, y: 420 })
    expect(shownAt('gn_b')).toEqual({ x: 500, y: 420 })
    await settle(6)
    expect(storedAt('gn_b')).toEqual({ x: 500, y: 420 })
  })

  it('draws a card that is not held where the Graph has it, as before', async () => {
    await mountCenter()
    const tmp = await placeCard(300, 200)
    await settle(6)
    answerSave()
    await settle(4)
    expect(shownAt(tmp)).toBeNull()
    expect(shownAt('gn_t')).toEqual({ x: 300, y: 200 })
    expect(shownAt('gn_b')).toEqual({ x: 260, y: 0 })
  })
})

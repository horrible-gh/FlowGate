import { beforeEach, describe, expect, it } from 'vitest'
import { settle } from '@testkit/time/settle'
import { measuredCanvas, mountCanvasScreen, recordedDrafts } from '@testkit/seed/features/designer/center/canvasScreen'
import type { FlowGraph, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftContent } from '@/features/designer/center/graph/flowGraphSource'

const node = (id: string, x: number): FlowGraphNode => ({
  id, kind: 'task', title: `카드 ${id}`, state: 'draft', docType: 'T', x, y: 0, movable: true, structureEditable: true,
  definition: { nodeType: 'document', docType: 'T', paletteItemId: 'task', label: `카드 ${id}`, assignee: null },
  titleState: { title: null, titleSource: null, version: 0 },
})

const GRAPH: FlowGraph = {
  flowId: 'f1', ownership: 'graph', viewMode: 'draft', latestRevisionNo: 1,
  nodes: [node('n_a', 0), node('n_b', 300)],
  edges: [{ id: 'ge_1', source: 'n_a', target: 'n_b', edgeClass: 'execution', editable: true }],
  draft: { version: 2, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: 1 },
}

describe('the Canvas key handler', () => {
  beforeEach(() => {
    measuredCanvas()
  })

  it('ignores keys from any text field and still removes the selected draft node on the Canvas itself', async () => {
    const saved: FlowDraftContent[] = []
    const { wrapper, center } = await mountCanvasScreen({ graph: GRAPH, source: recordedDrafts(saved) })
    const shown = () => {
      const load = center.state.graphs.f1
      if (load?.status !== 'ready') throw new Error('not ready')
      return load.graph as FlowGraph
    }
    center.selectNode('f1', 'n_a')
    await settle()
    // An edit the undo key could take back.
    expect(center.removeEdge('f1', 'ge_1')).toBe(true)
    await settle(4)
    expect(shown().edges).toEqual([])
    const canvas = wrapper.get('[data-test="designer-canvas"]').element
    const field = document.createElement('input')
    canvas.appendChild(field)
    for (const init of [{ key: 'Delete' }, { key: 'Backspace' }, { key: 'z', ctrlKey: true }]) {
      field.dispatchEvent(new KeyboardEvent('keydown', { ...init, bubbles: true }))
    }
    await settle(4)
    expect(shown().nodes.map((n) => n.id)).toEqual(['n_a', 'n_b'])
    expect(shown().edges).toEqual([])
    field.remove()
    // The same key on the Canvas itself still removes the selected draft node.
    canvas.dispatchEvent(new KeyboardEvent('keydown', { key: 'Delete', bubbles: true }))
    await settle(4)
    expect(shown().nodes.map((n) => n.id)).toEqual(['n_b'])
  })
})

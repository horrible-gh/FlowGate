import { describe, expect, it } from 'vitest'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { argsOf, dataTransfer } from '@testkit/seed/features/designer/center/centerSessionFake'
import { recordCalls } from '@testkit/seed/features/git/gitSourceFake'
import { createDesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph, FlowGraphCardDocument } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftContent, FlowGraphSource } from '@/features/designer/center/graph/flowGraphSource'
import { toInspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { paletteNodeSpec, readPaletteDragData } from '@/features/palette/paletteCatalog'

const line = (slot: string, docType: string, docId: string | null, author: 'human' | 'run'): FlowGraphCardDocument => ({
  slot, docType, author, docId, title: `구현 · ${slot}`, status: 'draft', docReviewStatus: null,
})
const TASK_LINES = [line('instruction', 'T', 'f1.0002-T', 'human'), line('report', 'TR', 'f1.0003-TR', 'run')]

describe('Center session: a placed card has its lines at once', () => {
  it('gives the selected card Inspector target its lines and document from the answer of the save, with no second read of the Flow', async () => {
    const clock = fakeClock()
    const read: FlowGraph = {
      flowId: 'f1',
      ownership: 'unassigned',
      nodes: [],
      edges: [],
      draft: { version: 0, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null },
      viewMode: null,
    }
    const recorded = recordCalls<FlowGraphSource>({
      isSample: false,
      loadGraph: async () => read,
      saveLayout: async () => ({ ignoredNodeIds: [] }),
      saveDraft: async (_p: string, _f: string, version: number, content: FlowDraftContent) => {
        const key = content.nodes.find((node) => node.isNew)?.key
        return { version: version + 1, keyMap: key ? { [key]: 'gn_t' } : {}, cardDocuments: { gn_t: TASK_LINES } }
      },
    })
    const center = createDesignerCenterSession({
      source: recorded.source,
      layoutSaveDelayMs: 50,
      draftSaveDelayMs: 50,
      readDrop: (transfer) => {
        const definition = readPaletteDragData(transfer)
        return definition ? paletteNodeSpec(definition) : null
      },
    })
    center.setProject('p')
    center.openFlow({ projectId: 'p', flowId: 'f1', flowName: 'F1' })
    await settle(4)
    expect(center.dropOnCanvas('f1', dataTransfer('task') as unknown as DataTransfer, 100, 100)).toBe(true)
    const local = (center.state.graphs.f1 as { graph: FlowGraph }).graph.nodes.find((node) => node.id.startsWith('tmp_'))!
    center.selectNode('f1', local.id)
    expect(toInspectorTarget(center.activeSelection.value)?.cardDocuments).toEqual([])
    await clock.advance(100)
    await settle(6)
    const target = toInspectorTarget(center.activeSelection.value)!
    expect(target.nodeId).toBe('gn_t')
    expect(target.cardDocuments).toEqual(TASK_LINES)
    expect(target.docId).toBe('f1.0002-T')
    // The lines came from the answer of the save: the Flow was read once, when it opened, and not again.
    expect(argsOf(recorded.calls, 'loadGraph')).toHaveLength(1)
  })
})

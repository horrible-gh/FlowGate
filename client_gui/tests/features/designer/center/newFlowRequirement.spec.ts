import { describe, expect, it } from 'vitest'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftContent, FlowGraphSource } from '@/features/designer/center/graph/flowGraphSource'

const SAVE_DELAY_MS = 10

const emptyGraph = (extra: Partial<FlowGraph> = {}): FlowGraph => ({
  flowId: 'f1',
  ownership: 'unassigned',
  nodes: [],
  edges: [],
  draft: { version: 0, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null },
  viewMode: null,
  ...extra,
})

function setup(graph: FlowGraph) {
  const drafts: Array<{ version: number; content: FlowDraftContent }> = []
  const source: FlowGraphSource = {
    isSample: false,
    loadGraph: async () => graph,
    saveLayout: async () => ({ ignoredNodeIds: [] }),
    saveDraft: async (_p, _f, version, content) => {
      drafts.push({ version, content })
      const keyMap: Record<string, string> = {}
      content.nodes.filter((n) => n.isNew).forEach((n, i) => (keyMap[n.key] = `gn_seed${i}`))
      return { version: version + 1, keyMap }
    },
    validateDraft: async () => ({ confirmable: true, issues: [] }),
    confirmDraft: async () => 1,
  }
  const session = createDesignerCenterSession({ source, layoutSaveDelayMs: SAVE_DELAY_MS, draftSaveDelayMs: SAVE_DELAY_MS })
  session.setProject('p')
  return { session, drafts }
}

const shownNodes = (session: DesignerCenterSession): FlowGraphNode[] => {
  const load = session.state.graphs.f1
  return load?.status === 'ready' ? load.graph.nodes : []
}

// The desktop create asks the server for the requirement start card; the screen never adds a default node to a
// just opened Flow.
describe('a new Flow starts with one requirement node', () => {
  it('adds nothing to a just created, empty Flow, with no draft save from the screen', async () => {
    const clock = fakeClock()
    const { session, drafts } = setup(emptyGraph())
    session.openFlow({ projectId: 'p', flowId: 'f1', flowName: 'F1' })
    await clock.advance(SAVE_DELAY_MS)
    await settle(2)
    expect(drafts).toEqual([])
    expect(shownNodes(session)).toEqual([])
  })

  it('shows the requirement card the server made with the Flow, without saving anything', async () => {
    const clock = fakeClock()
    const created = emptyGraph({ nodes: [{ id: 'gn_r', kind: 'requirement', title: '요구사항', state: null, x: 0, y: 0, movable: true }] })
    const { session, drafts } = setup(created)
    session.openFlow({ projectId: 'p', flowId: 'f1', flowName: 'F1' })
    await clock.advance(SAVE_DELAY_MS)
    session.retryGraph('f1')
    await clock.advance(SAVE_DELAY_MS)
    await settle(2)
    expect(drafts).toEqual([])
    expect(shownNodes(session).map((n) => [n.id, n.kind, n.title])).toEqual([['gn_r', 'requirement', '요구사항']])
  })
})

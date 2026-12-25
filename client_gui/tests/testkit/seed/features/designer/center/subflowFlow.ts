// A Flow with one subflow card for the Center specs: its main Canvas and the inside, as the server's Canvas read has them.
import type { FlowCanvasNode, FlowSubflowProgress } from '@/features/project'
import { toFlowGraph } from '@/features/designer/center/graph/serverFlowGraphSource'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowGraphSource } from '@/features/designer/center/graph/flowGraphSource'
import { canvas } from '@testkit/seed/features/designer/center/canvasReadFixture'

export const SUBFLOW_KEY = 'gn_s'

const ref = (cardNo: number) => ({ cardNo, local: `#${cardNo}`, short: `F1-${cardNo}`, moduleRef: null, full: `p.m.F1-${cardNo}` })

function card(nodeKey: string, kind: string, title: string, x: number, more: Partial<FlowCanvasNode> = {}): FlowCanvasNode {
  return { ...canvas().nodes[0]!, nodeKey, kind, docType: null, title, state: 'waiting', position: { x, y: 0, source: 'saved' }, ...more }
}

/** The main Canvas: a work card and the subflow card. */
export function mainGraph(progress: FlowSubflowProgress = { cards: 2, done: 1, state: 'running' }): FlowGraph {
  return toFlowGraph(canvas({
    nodes: [card('gn_a', 'task', 'A', 0), card(SUBFLOW_KEY, 'subflow', 'Payment', 260, { cardRef: ref(5), subflow: progress })],
    edges: [],
    viewport: { x: 10, y: 20, zoom: 0.5 },
  }))
}

/** The inside: the start, one work card and the end. */
export function innerGraph(progress: FlowSubflowProgress = { cards: 2, done: 1, state: 'running' }): FlowGraph {
  return toFlowGraph(canvas({
    nodes: [
      card('gn_in', 'subflow_start', 'Payment', 0, { cardRef: null }),
      card('gn_b', 'task', 'B', 260),
      card('gn_out', 'subflow_end', 'Payment', 520, { cardRef: null }),
    ],
    edges: [],
    viewport: { x: -7, y: 3, zoom: 0.8 },
    subflow: { nodeKey: SUBFLOW_KEY, cardRef: ref(5), title: 'Payment', startNodeKey: 'gn_in', endNodeKey: 'gn_out', ...progress },
  }))
}

/**
 * The server of a Flow with revision 1 confirmed (the card `gn_a`) and no draft yet. The first draft save stores a draft
 * with the subflow. As on the server, the default view draws the revision and answers 404 for a subflow it does not have;
 * only `view=draft` has it until the draft is confirmed. `reads`: every Canvas read as `[view, subflow]`.
 */
export function confirmedFlowServer() {
  const server = {
    reads: [] as Array<[string | null, string | null]>,
    layouts: [] as Array<string | null>,
    hasDraft: false,
    confirmed: false,
    /** Runs before a draft view is answered. */
    onDraftRead: () => {},
    /** The node ids the next layout saves answer as not stored, one entry per save. */
    ignored: [] as string[][],
  }
  const refuse = (status: number) => Object.assign(new Error(`HTTP ${status}`), { status })
  const source: FlowGraphSource = {
    isSample: false,
    loadGraph: async (_p, _f, view, subflow) => {
      server.reads.push([view ?? null, subflow ?? null])
      const draftView = view === 'draft'
      if (draftView) server.onDraftRead()
      if (draftView && !server.hasDraft) throw refuse(404)
      const hasSubflow = draftView || server.confirmed
      if (subflow && !hasSubflow) throw refuse(404)
      const graph = subflow ? innerGraph() : mainGraph()
      const revisionNo = server.confirmed ? 2 : 1
      return {
        ...graph,
        nodes: hasSubflow ? graph.nodes : graph.nodes.filter((node) => node.id !== SUBFLOW_KEY),
        ownership: 'graph',
        viewMode: draftView ? 'draft' : 'revision',
        latestRevisionNo: revisionNo,
        viewRevisionNo: draftView ? null : revisionNo,
        draft: server.hasDraft ? { version: 1, editable: draftView, confirmable: true, blockedReason: null, baseRevisionNo: 1 } : null,
      }
    },
    saveLayout: async (_p, _f, _change, subflow) => {
      server.layouts.push(subflow ?? null)
      return { ignoredNodeIds: server.ignored.shift() ?? [] }
    },
    saveDraft: async (_p, _f, version, content) => {
      server.hasDraft = true
      return { version: version + 1, keyMap: Object.fromEntries(content.nodes.filter((node) => node.isNew).map((node) => [node.key, SUBFLOW_KEY])) }
    },
    findCard: async (_p, _f, nodeKey) => (nodeKey === 'gn_b' && (server.hasDraft || server.confirmed) ? { subflowKey: SUBFLOW_KEY } : null),
  }
  return { server, source }
}

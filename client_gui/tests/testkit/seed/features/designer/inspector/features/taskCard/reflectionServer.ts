// The reflection summary of one card as the server answers it, and the Inspector target of that card.
import type { FlowGraph, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import { toInspectorTarget, type InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { PROJECT_ID } from '@testkit/seed/features/designer/inspector/inspectorSelections'

export const REFLECTION_FLOW = 'f'
export const REFLECTION_NODE = 'gn_a'

/** The summary body of a card with `commits` commits (none: nothing was reflected yet). */
export const reflectionSummaryBody = (commits: number) => ({
  flow_id: REFLECTION_FLOW,
  node_key: REFLECTION_NODE,
  commit_count: commits,
  work_count: commits,
  revert_count: 0,
  file_count: commits ? 13 : 0,
  counts: { M: commits ? 9 : 0, A: commits ? 4 : 0, D: 0 },
  unrecorded_count: 0,
  missing_count: 0,
  store_available: true,
  revertible: true,
})

export interface ReflectionServer {
  /** The number of commits the next summary read answers. */
  setCommits: (commits: number) => void
  /** Every summary read received, in order. */
  reads: () => RecordedRequest[]
}

/** Answer the summary read of every card; the commit count starts at `commits` and `setCommits` changes it. */
export function reflectionServer(commits = 0): ReflectionServer {
  let current = commits
  const route = apiFake.on('GET /api/v1/flows/:flow/nodes/:node/reflections/summary', () => apiFake.ok(reflectionSummaryBody(current)))
  return { setCommits: (next) => { current = next }, reads: () => route.requests }
}

/** The Inspector target of a stored task card of the Flow `REFLECTION_FLOW`. */
export function reflectionTarget(): InspectorTarget {
  const node: FlowGraphNode = {
    id: REFLECTION_NODE,
    kind: 'task',
    title: 'A',
    docType: 'T',
    x: 0,
    y: 0,
    definition: { nodeType: 'document', docType: 'T', paletteItemId: null, label: 'A', assignee: null, rootBound: false },
    cardDocuments: [],
  }
  const graph: FlowGraph = {
    flowId: REFLECTION_FLOW,
    nodes: [node],
    edges: [],
    ownership: 'graph',
    viewMode: 'draft',
    draft: { version: 1, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null },
  }
  return toInspectorTarget({ projectId: PROJECT_ID, graph, node })!
}

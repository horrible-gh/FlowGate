// which Edges the work has already gone through, from the actual state
// of their two Nodes (the server's document review / node_run state, P0008 §2.3). Only an
// execution Edge can be progressed: it is progressed when its source Node is done and its target
// Node has been reached (it shows any state past `draft`). A reference Edge (document relation
// such as triggered_by / target) or an Edge without a class has no execution meaning, so it is
// never progressed whatever its two Nodes show. A progressed Edge is drawn apart from one not yet
// taken and can never be removed. Pure: no Vue, no transport.
//
// an execution Edge leaving a requirement Node is progressed as soon
// as its target has been reached. The Requirement is the workflow root: its document stays
// `wf_in_progress` (Canvas `in_progress`) until the whole workflow ends, so "source done" never
// held for it while the work had already gone past it.
import type { FlowGraph, FlowGraphEdge, FlowGraphNode } from './flowGraph'
import { subflowReach, subflowRole } from './subflow'

/** Node states that mean "the work has arrived here" (P0008 §2.3 Canvas states, `draft` excluded). */
const REACHED_STATES: ReadonlySet<string> = new Set(['in_progress', 'review', 'done', 'blocked'])

/**
 * The node's state as its arrows read it: a subflow card tells how far its inside is, in a document card's words.
 * A stopped inside (needs intervention, conflict) reads `blocked`: the work has arrived, so the line stays progressed,
 * but nothing flows into it.
 */
export function arrowState(node: Pick<FlowGraphNode, 'kind' | 'definition' | 'state' | 'subflow'>): string | null {
  if (subflowRole(node) !== 'card') return node.state ?? null
  const state = node.subflow?.state
  if (state === 'intervention' || state === 'conflict') return 'blocked'
  const reach = subflowReach(state)
  return reach === 'done' ? 'done' : reach === 'reached' ? 'in_progress' : null
}

/** Ids of the progressed Edges of `graph`. */
export function progressedEdgeIds(graph: FlowGraph): Set<string> {
  const states = new Map(graph.nodes.map((node) => [node.id, arrowState(node)] as const))
  const requirements = new Set(graph.nodes.filter((node) => node.kind === 'requirement').map((node) => node.id))
  const out = new Set<string>()
  for (const edge of graph.edges) {
    if (isProgressed(edge, states, requirements)) out.add(edge.id)
  }
  return out
}

export function isEdgeProgressed(graph: FlowGraph, edgeId: string): boolean {
  return progressedEdgeIds(graph).has(edgeId)
}

function isProgressed(
  edge: FlowGraphEdge,
  states: ReadonlyMap<string, string | null>,
  requirements: ReadonlySet<string>,
): boolean {
  if (edge.edgeClass !== 'execution') return false
  const target = states.get(edge.target)
  if (!target || !REACHED_STATES.has(target)) return false
  return requirements.has(edge.source) || states.get(edge.source) === 'done'
}

// The subflow cards of the FlowGate Graph Model. A Flow has its main Canvas and, for each subflow card on it, one inner
// Canvas that starts at a start card and ends at an end card (one level only). A Canvas is named by the subflow card's
// node key; the main Canvas has no key (null).
import type { FlowGraph, FlowGraphNode } from './flowGraph'
import type { FlowGraphSource } from './flowGraphSource'
import type { FlowSubflowProgress } from '@/features/project'

export const SUBFLOW_NODE_TYPE = 'subflow'
export const SUBFLOW_START_NODE_TYPE = 'subflow_start'
export const SUBFLOW_END_NODE_TYPE = 'subflow_end'

/** `card`: a subflow card of the main Canvas; `start` / `end`: the two fixed cards of an inner Canvas. */
export type SubflowRole = 'card' | 'start' | 'end'

const ROLES: ReadonlyMap<string, SubflowRole> = new Map<string, SubflowRole>([
  [SUBFLOW_NODE_TYPE, 'card'], [SUBFLOW_START_NODE_TYPE, 'start'], [SUBFLOW_END_NODE_TYPE, 'end'],
])

const roleOf = (key: string | null | undefined): SubflowRole | null => (key ? ROLES.get(key) ?? null : null)

/** Which of the three subflow cards the node is, or null (every other card). */
export function subflowRole(node: Pick<FlowGraphNode, 'kind' | 'definition'> | null | undefined): SubflowRole | null {
  return node ? roleOf(node.definition?.nodeType) ?? roleOf(node.kind) : null
}

/** The key one Canvas of a Flow is kept under in this browser: the Flow id for the main Canvas. */
export function canvasId(flowId: string, subflowKey: string | null | undefined): string {
  return subflowKey ? `${flowId}#${subflowKey}` : flowId
}

/** The Flow and the subflow (null = the main Canvas) of a canvasId. */
export function parseCanvasId(id: string): { readonly flowId: string; readonly subflowKey: string | null } {
  const at = id.indexOf('#')
  return at < 0 ? { flowId: id, subflowKey: null } : { flowId: id.slice(0, at), subflowKey: id.slice(at + 1) }
}

/**
 * What a subflow's state means for the arrows around its card, in the words of a document card's state: `done`, `reached`
 * (work inside has begun) or `waiting`.
 */
export function subflowReach(state: string | null | undefined): 'done' | 'reached' | 'waiting' {
  if (state === 'done') return 'done'
  return state === 'running' || state === 'intervention' || state === 'conflict' || state === 'merging' ? 'reached' : 'waiting'
}

/** The subflow card `subflowKey` of a shown main Graph. */
export const subflowCard = (graph: FlowGraph | null, subflowKey: string): FlowGraphNode | null =>
  graph?.nodes.find((node) => node.id === subflowKey && subflowRole(node) === 'card') ?? null

/** One subflow as the project tree lists it, told by a shown Graph. */
export interface ShownSubflow extends FlowSubflowProgress {
  nodeKey: string
  name: string
  ref: string | null
}

/** The subflows a shown Graph tells of: every one on the main Canvas, the open one alone on an inner Canvas. */
export function shownSubflows(graph: FlowGraph): { rows: ShownSubflow[]; complete: boolean } {
  const inside = graph.subflow
  if (inside) {
    const { nodeKey, title, cardRef, cards, done, state } = inside
    return { rows: [{ nodeKey, name: title, ref: cardRef?.local ?? null, cards, done, state }], complete: false }
  }
  return {
    rows: graph.nodes.filter((node) => subflowRole(node) === 'card').map((node) => ({
      nodeKey: node.id, name: node.title, ref: node.cardRef?.local ?? null, ...(node.subflow ?? { cards: 0, done: 0, state: 'waiting' }),
    })),
    complete: true,
  }
}

/**
 * One read of a Flow's Canvas; the main Canvas and the default view name nothing.
 *
 * The default view of a Flow with a confirmed revision draws that revision, so it knows no subflow that only the stored
 * draft has yet (404). The inside is then read from the draft; a draft confirmed between the two reads is found by the
 * default view again. Only a 404 of all three means that the subflow is gone.
 */
export function loadCanvasGraph(
  source: Pick<FlowGraphSource, 'loadGraph'>, projectId: string, flowId: string, view: string | undefined, subflowKey: string | null,
): Promise<FlowGraph> {
  if (!subflowKey) return view ? source.loadGraph(projectId, flowId, view) : source.loadGraph(projectId, flowId)
  const read = (of: string | undefined) => source.loadGraph(projectId, flowId, of, subflowKey)
  if (view) return read(view)
  const orElse = (next: string | undefined) => (error: unknown) => {
    if ((error as { status?: unknown } | null)?.status !== 404) throw error
    return read(next)
  }
  return read(undefined).catch(orElse('draft')).catch(orElse(undefined))
}

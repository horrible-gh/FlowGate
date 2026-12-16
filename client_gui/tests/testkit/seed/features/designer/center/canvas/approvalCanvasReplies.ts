// Canvas read bodies of a Graph Flow holding one chosen node, for the specs of canvas cards that show approval states.
import { flowCanvasBody } from '@testkit/seed/features/designer/flowCanvasReplies'

/** The Canvas read of a Graph Flow (graph projection) that holds only `node`, merged over the default node, with no edges. */
export function graphCanvasBody(flowId: string, node: Record<string, unknown>): Record<string, unknown> {
  const base = flowCanvasBody(flowId, 'graph')
  return { ...base, projection: 'graph', nodes: [{ ...base.nodes[0], ...node }], edges: [] }
}

// Server replies of the Flow canvas read: two document nodes joined by one reference edge, and the Flow archive state.
import { apiFake, type RouteHandle } from '@testkit/network/apiFake'

/** The canvas answer of one Flow in the server shape: a requirement node and a research node joined by one edge. */
export function flowCanvasBody(flowId: string, ownership = 'unassigned') {
  const node = (seq: number, type: string, kind: string, title: string) => ({
    node_key: `doc:${flowId}.000${seq}-${type}`,
    identity_source: 'document',
    origin: 'document',
    kind,
    doc_type: type,
    title,
    state: 'done',
    position: { x: 260 * (seq - 1), y: 0, source: 'auto' },
    editable: { move: true, structure: false },
    document: null,
    slot: null,
    graph_node: null,
    node_run: null,
  })
  return {
    ok: true,
    server_ts: '2026-10-08T05:30:12.481+00:00',
    flow_id: flowId,
    project_id: 'p',
    ownership: { state: ownership, sequence_root_doc_id: null, graph_revision_no: null, assigned_at: null },
    projection: 'documents',
    view: null,
    graph: { draft: null, latest_revision_no: null, root_binding: null },
    nodes: [node(1, 'R', 'requirement', '요구사항'), node(2, 'N', 'research', '조사지시')],
    edges: [
      {
        edge_id: `ref:triggered_by:${flowId}.0001-R>${flowId}.0002-N`,
        edge_class: 'reference',
        origin: 'document_relation',
        source: `doc:${flowId}.0001-R`,
        target: `doc:${flowId}.0002-N`,
        relation: 'triggered_by',
        condition: null,
        editable: false,
      },
    ],
    external_relations: [],
    viewport: null,
    run: null,
    identity: { sequence_tag: null, rematched: false, retired_node_keys: [] },
    collapsed: { applied: [], ignored_keys: [], hidden_counts: {} },
  }
}

export interface FlowCanvasRoutes {
  canvas: RouteHandle
  archive: RouteHandle
}

/**
 * Answer the canvas read and the archive state of any Flow. Every Flow gets `flowCanvasBody` with the given ownership; the
 * archive state says the run has not completed. Register a later route with `apiFake.on` to change one answer.
 */
export function flowCanvasReplies(ownership = 'unassigned'): FlowCanvasRoutes {
  return {
    canvas: apiFake.on('GET /api/v1/flows/:flow/canvas', (request) => {
      const flowId = decodeURIComponent(request.path.split('/')[4] ?? '')
      return apiFake.ok(flowCanvasBody(flowId, ownership))
    }),
    archive: apiFake.on('GET /api/v1/flows/:flow/archive', apiFake.ok({ ok: true, archived: false, eligible: false, reason: 'run_not_completed' })),
  }
}

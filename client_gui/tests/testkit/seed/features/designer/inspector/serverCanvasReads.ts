// Server Canvas reads of a sequence Flow and of a Graph Flow, answered through apiFake into a real Center session.
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import { createServerFlowGraphSource } from '@/features/designer/center/graph/serverFlowGraphSource'
import { fetchFlowCanvas, saveFlowCanvasLayout } from '@/features/project/flowCanvasApi'
import { apiFake, type RouteHandle } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { waitUntil } from '@testkit/time/waitUntil'

export const SERVER_PROJECT = 'flowgate'
export const SERVER_SEQUENCE_FLOW = 'flowgate.v02.0048'
export const SERVER_GRAPH_FLOW = 'flowgate.v02.0049'

/** The Canvas read of a sequence Flow: an approved requirement and a task slot whose report was rejected (its slot Node is `blocked`). */
export const SERVER_SEQUENCE_CANVAS = {
  flow_id: SERVER_SEQUENCE_FLOW,
  project_id: SERVER_PROJECT,
  ownership: { state: 'v01', sequence_root_doc_id: `${SERVER_SEQUENCE_FLOW}.0001-R`, graph_revision_no: null, assigned_at: null },
  projection: 'sequence',
  view: null,
  graph: { draft: null, latest_revision_no: null, root_binding: null },
  nodes: [
    {
      node_key: `doc:${SERVER_SEQUENCE_FLOW}.0001-R`, identity_source: 'document', origin: 'document',
      kind: 'requirement', doc_type: 'R', title: '하단 인스펙터', state: 'done',
      position: { x: 0, y: 0, source: 'saved' }, editable: { move: true, structure: false },
      document: { doc_id: `${SERVER_SEQUENCE_FLOW}.0001-R`, type_code: 'R', seq: 1, title: '하단 인스펙터', doc_review_status: 'approved', status: 'closed', supersedes: [] },
      slot: null, graph_node: null, node_run: null,
    },
    {
      node_key: 'slot_t1', identity_source: 'sequence_slot', origin: 'sequence_slot',
      kind: 'task', doc_type: 'TR', title: 'T#1 결과', state: 'blocked',
      position: { x: 260, y: 0, source: 'auto' }, editable: { move: true, structure: false },
      document: { doc_id: `${SERVER_SEQUENCE_FLOW}.0011-TR`, type_code: 'TR', seq: 11, title: 'T#1 결과', doc_review_status: 'rejected', status: 'open', supersedes: [`${SERVER_SEQUENCE_FLOW}.0009-TR`] },
      slot: { item_id: 4821, item_seq: 11, order: 4, type: 'TR', label: 'T#1 결과', derived_status: 'rejected', protected: false, source_wp_card_id: 'c_t1' },
      graph_node: null, node_run: null,
    },
  ],
  edges: [],
  external_relations: [],
  viewport: null,
  run: null,
}

/** The Canvas read of a Graph Flow: a report card waiting for review with its node run, and a gate card without a document. */
export const SERVER_GRAPH_CANVAS = {
  flow_id: SERVER_GRAPH_FLOW,
  project_id: SERVER_PROJECT,
  ownership: { state: 'graph', sequence_root_doc_id: null, graph_revision_no: 2, assigned_at: '2026-10-09T00:00:00Z' },
  projection: 'graph',
  view: { mode: 'revision', revision_no: 2, draft_version: null },
  graph: { draft: null, latest_revision_no: 2, root_binding: { node_key: 'gn_req', doc_id: `${SERVER_GRAPH_FLOW}.0001-R`, bound_at_revision_no: 1 } },
  nodes: [
    {
      node_key: 'gn_tr', identity_source: 'graph_node', origin: 'graph_revision',
      kind: 'task', doc_type: 'TR', title: '구현 레포트', state: 'in_progress',
      position: { x: 0, y: 0, source: 'saved' }, editable: { move: true, structure: false },
      document: { doc_id: `${SERVER_GRAPH_FLOW}.0004-TR`, type_code: 'TR', seq: 4, title: '구현 레포트', doc_review_status: 'pending_review', status: 'open', supersedes: [] },
      slot: null,
      graph_node: { node_type: 'document', label: '구현 레포트', palette_item_id: 'doc_tr', assignee: null, root_bound: false },
      node_run: { status: 'waiting_review', opened_at: '2026-10-09T01:00:00Z', finished_at: null, result_doc_id: `${SERVER_GRAPH_FLOW}.0004-TR` },
    },
    {
      node_key: 'gn_gate', identity_source: 'graph_node', origin: 'graph_revision',
      kind: 'approval', doc_type: null, title: '확인', state: 'draft',
      position: { x: 260, y: 0, source: 'saved' }, editable: { move: true, structure: false },
      document: null, slot: null,
      graph_node: { node_type: 'gate', label: '확인', palette_item_id: 'gate', assignee: null, root_bound: false },
      node_run: null,
    },
  ],
  edges: [],
  external_relations: [],
  viewport: null,
  run: { run_id: 'r1', status: 'running' },
}

/**
 * Answer the Canvas read of each given Flow (by its Flow id; any other Flow is not found) and every other read with
 * "not found": the Inspector features read more than the header needs.
 */
export function serveCanvases(canvases: Record<string, unknown>): RouteHandle {
  answerReadsNotFound()
  return apiFake.on('GET /api/v1/flows/:flow/canvas', (request) => {
    const flowId = decodeURIComponent(request.path.split('/')[4] ?? '')
    return flowId in canvases ? apiFake.ok(canvases[flowId]) : notFound()
  })
}

/** A Center session over the server Graph source, in the project of the canvases above. */
export function serverSession(canvases: Record<string, unknown>): DesignerCenterSession {
  serveCanvases(canvases)
  const source = createServerFlowGraphSource({ loadFlowCanvas: fetchFlowCanvas, saveFlowCanvasLayout })
  const center = createDesignerCenterSession({ source })
  center.setProject(SERVER_PROJECT)
  return center
}

/** Open a Flow in the session and wait until its Graph is read. */
export async function openFlowReady(center: DesignerCenterSession, flowId: string): Promise<void> {
  center.openFlow({ projectId: SERVER_PROJECT, flowId, flowName: flowId })
  await waitUntil(() => center.activeGraphLoad.value?.status === 'ready')
}

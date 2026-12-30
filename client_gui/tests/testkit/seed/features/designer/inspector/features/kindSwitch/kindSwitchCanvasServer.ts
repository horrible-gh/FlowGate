// A small server for the kind switch seen through the Designer's Center session: the Canvas of one Flow whose root document
// the converter switches (or refuses), a second unassigned Flow for the tab cases, and the document reads of both roots.
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import {
  ACTIVITY_ROUTE,
  CONVERT_ROUTE,
  DOCUMENT_ROUTE,
  FLOW,
  QA_ROUTE,
  ROOT_B,
  ROOT_R,
  docIdOf,
  recordedConverts,
  recordedDocumentReads,
  type ConvertRequest,
} from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchServer'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'


export const CANVAS_ROUTE = 'GET /api/v1/flows/:flow/canvas'

/** The node key of the root on a Graph Flow (the start Node); every other projection keys it by the document. */
export const START_KEY = 'gn_start000001'

/** A second unassigned Flow, opened in another tab. */
export const OTHER = 'flowgate.v02.0051'
export const OTHER_ROOT = `${OTHER}.0001-R`

/** A document id a spec may list as superseded by the first Flow's root: only the documents tab reads the documents a card superseded. */
export const UNREAD_PREVIOUS = `${FLOW}.0000-R`

export type FlowOwnership = 'unassigned' | 'v01' | 'graph' | 'conflict'

export interface CanvasServer {
  /** Who owns the first Flow; a switch is refused on a sequence and an ownership conflict. */
  ownership: FlowOwnership
  /** The latest revision of a Graph Flow; its Canvas always shows revision 1. */
  latestRevisionNo: number
  /** The id of the first Flow's root document: a switch changes its last letter. */
  rootId: string
  /** The ids the Canvas lists as superseded by the first Flow's root document (none by default). */
  supersedes: string[]
  /** The next switch is answered with this reply (once). */
  refusal: Reply | null
  /** The next switch waits; the returned function answers it as the server would answer it at that moment. */
  holdNextConvert: () => () => void
  /** Reads of one Flow's Canvas. */
  canvasReads: (flowId: string) => RecordedRequest[]
  documentReads: (docId?: string) => RecordedRequest[]
  converts: () => ConvertRequest[]
}

const typeOf = (docId: string): string => docId.slice(-1)

/** The first Flow's root node in the shape the Canvas read gives it. */
function rootNode(server: CanvasServer) {
  const type = typeOf(server.rootId)
  const graph = server.ownership === 'graph' || server.ownership === 'conflict'
  return {
    node_key: graph ? START_KEY : `doc:${server.rootId}`,
    identity_source: graph ? 'graph_node' : 'document',
    origin: graph ? 'graph_node' : 'document',
    kind: 'requirement',
    doc_type: type,
    title: '새 요구사항',
    state: 'draft',
    position: { x: 0, y: 0, source: 'auto' },
    editable: { move: true, structure: false },
    document: { doc_id: server.rootId, type_code: type, seq: 1, title: '새 요구사항', doc_review_status: null, status: 'draft', supersedes: [...server.supersedes] },
    slot: server.ownership === 'v01' ? { item_id: 1, item_seq: 1, order: 0, type, label: '요구', derived_status: 'done', protected: true, source_wp_card_id: null } : null,
    graph_node: graph ? { node_type: 'document', label: '요구', palette_item_id: 'doc_r', assignee: null, root_bound: true } : null,
    node_run: null,
  }
}

function canvasOf(server: CanvasServer) {
  const graph = server.ownership === 'graph' || server.ownership === 'conflict'
  return {
    flow_id: FLOW,
    project_id: 'flowgate',
    ownership: {
      state: server.ownership,
      sequence_root_doc_id: server.ownership === 'v01' || server.ownership === 'conflict' ? server.rootId : null,
      graph_revision_no: graph ? 1 : null,
      assigned_at: null,
    },
    projection: graph ? 'graph' : server.ownership === 'v01' ? 'sequence' : 'documents',
    view: graph ? { mode: 'revision', revision_no: 1, draft_version: null } : null,
    graph: { draft: null, latest_revision_no: graph ? server.latestRevisionNo : null, root_binding: null },
    nodes: [rootNode(server)],
    edges: [],
    external_relations: [],
    viewport: null,
    run: null,
  }
}

/** The second Flow's Canvas: an unassigned Flow whose root is an R document (it shows a switch too). */
function otherCanvasOf(server: CanvasServer) {
  const raw = canvasOf(server)
  const node = raw.nodes[0]
  return {
    ...raw,
    flow_id: OTHER,
    ownership: { state: 'unassigned', sequence_root_doc_id: null, graph_revision_no: null, assigned_at: null },
    projection: 'documents',
    view: null,
    graph: { draft: null, latest_revision_no: null, root_binding: null },
    nodes: [
      {
        ...node,
        node_key: `doc:${OTHER_ROOT}`,
        identity_source: 'document',
        origin: 'document',
        doc_type: 'R',
        document: { ...node.document, doc_id: OTHER_ROOT, type_code: 'R', supersedes: [] },
        slot: null,
        graph_node: null,
      },
    ],
  }
}

/** Answer the Canvas reads, the document reads and the switch of the two Flows; every other read is "not found". */
export function kindSwitchCanvasServer(): CanvasServer {
  answerReadsNotFound()
  const server: CanvasServer = {
    ownership: 'unassigned',
    latestRevisionNo: 1,
    rootId: ROOT_R,
    supersedes: [],
    refusal: null,
    holdNextConvert: undefined as never,
    canvasReads: (flowId) => apiFake.requests.filter((request) => request.method === 'GET' && request.path === `/api/v1/flows/${encodeURIComponent(flowId)}/canvas`),
    documentReads: recordedDocumentReads,
    converts: recordedConverts,
  }

  const convert = (request: RecordedRequest): Reply => {
    if (server.refusal) {
      const reply = server.refusal
      server.refusal = null
      return reply
    }
    const docId = docIdOf(request)
    // The server's rule: an unassigned and a Graph Flow convert.
    if (server.ownership === 'conflict') return httpError(409, { error: 'flow_ownership_conflict', doc_id: docId, group_id: FLOW, graph_revision_no: 1 })
    if (server.ownership === 'v01') return httpError(409, { detail: 'Cannot convert root type after the workflow decision was taken.' })
    if (docId !== server.rootId) return httpError(404, { detail: `Document not found: ${docId}` })
    const newType = (request.body as { new_type: string }).new_type
    server.rootId = docId.replace(/-[RB]$/, `-${newType}`)
    return apiFake.ok({ data: { doc_id: server.rootId, project_id: 'flowgate', group_id: FLOW, type_code: newType, seq: 1, title: '새 요구사항', status: 'draft' } })
  }

  apiFake.on(CANVAS_ROUTE, (request) => apiFake.ok(request.path.split('/')[4] === OTHER ? otherCanvasOf(server) : canvasOf(server)))
  apiFake.on(DOCUMENT_ROUTE, (request) => {
    const docId = docIdOf(request)
    if (docId !== server.rootId && docId !== OTHER_ROOT) return httpError(404, { detail: `Document not found: ${docId}` })
    return apiFake.ok({ doc_id: docId, project_id: 'flowgate', group_id: docId === OTHER_ROOT ? OTHER : FLOW, type_code: typeOf(docId), seq: 1, title: '새 요구사항', status: 'draft', doc_review_status: null, group_disposed: false })
  })
  apiFake.on(ACTIVITY_ROUTE, (request) => apiFake.ok({ ok: true, active: false, group_id: request.query.group_id }))
  apiFake.on(QA_ROUTE, (request) => apiFake.ok({ qa: { doc_id: docIdOf(request), status: null, items: [] } }))
  apiFake.on(CONVERT_ROUTE, convert)

  server.holdNextConvert = () => {
    const held = apiFake.hold()
    let sent: RecordedRequest | null = null
    apiFake.on(CONVERT_ROUTE, (request) => {
      sent = request
      return held.reply
    }, convert)
    return () => {
      if (!sent) throw new Error('kindSwitchCanvasServer: the held switch has not reached the server')
      held.release(convert(sent))
    }
  }
  return server
}

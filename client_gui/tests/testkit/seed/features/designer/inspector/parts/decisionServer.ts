// A server for the document decisions of a card: the decision read (the review state, revision and capability of each document line) and
// the decision write, which can be held, refused, or committed with its answer lost.
import { apiFake, type RecordedRequest, type Reply, type ReplyInput, type RouteHandle } from '@testkit/network/apiFake'

export const decisionFlow = 'f'
export const decisionNode = 'gn_a'
export const decisionReadRoute = 'GET /api/v1/flows/:flow/nodes/:node/documents/decisions'
export const decisionWriteRoute = 'POST /api/v1/flows/:flow/nodes/:node/documents/:slot/decision'

export interface DecisionDocument {
  doc_id: string
  revision_no: number
  doc_review_status: string | null
}

export interface DecisionCapability {
  allowed: boolean
  reason?: { code: string }
}

/** The decision read as the server answers it. */
export interface DecisionBody {
  flow_id: string
  node_key: string
  context: {
    run_id: string | null
    graph_revision_no: number | null
    draft_version: number | null
    documents?: Record<string, { sha: string }>
  }
  decision_version: number
  documents: Record<string, DecisionDocument>
  capabilities: Record<string, Record<'approve' | 'reject', DecisionCapability>>
}

/** The server's view of a card whose slots each hold the document `doc_<slot>` (revision 3, not reviewed), both actions allowed. */
export function decisionBody(slots: readonly string[] = ['instruction', 'report'], flow = decisionFlow, node = decisionNode, version = 4): DecisionBody {
  return {
    flow_id: flow,
    node_key: node,
    context: {
      run_id: null,
      graph_revision_no: null,
      draft_version: 1,
      documents: Object.fromEntries(slots.map((slot, index) => [slot, { sha: `sha_${index}` }])),
    },
    decision_version: version,
    documents: Object.fromEntries(slots.map((slot) => [slot, { doc_id: `doc_${slot}`, revision_no: 3, doc_review_status: null }])),
    capabilities: Object.fromEntries(slots.map((slot) => [slot, { approve: { allowed: true }, reject: { allowed: true } }])),
  }
}

export interface DecisionServer {
  /** What the server holds; change it between requests like the server would. */
  body: DecisionBody
  /** Set the review state of every document (or of the given slots). */
  review(status: string | null, ...slots: string[]): void
  /** The decision reads and the decision writes sent so far. */
  reads(): RecordedRequest[]
  writes(): RecordedRequest[]
  /** The next writes get this reply, or what a function makes of the request, until `answerWritesNormally`. */
  answerWrites(reply: ReplyInput): void
  answerWritesNormally(): void
  /** Every write waits; the returned function answers them with the reply (default: the body as it is then). */
  holdWrites(): (reply?: Reply) => void
}

/** Answer the decision read of one card with a body, and the decision write with that body as it is after the write. */
export function decisionServer(body: DecisionBody = decisionBody()): DecisionServer {
  let override: ReplyInput | null = null
  const read: RouteHandle = apiFake.on(decisionReadRoute, () => apiFake.ok(structuredClone(body)))
  const write: RouteHandle = apiFake.on(decisionWriteRoute, (request) => {
    if (override === null) return apiFake.ok(structuredClone(body))
    return typeof override === 'function' ? override(request) : override
  })
  return {
    body,
    review(status, ...slots) {
      for (const slot of slots.length ? slots : Object.keys(body.documents)) body.documents[slot].doc_review_status = status
    },
    reads: () => read.requests,
    writes: () => write.requests,
    answerWrites(reply) {
      override = reply
    },
    answerWritesNormally() {
      override = null
    },
    holdWrites() {
      const held = apiFake.hold()
      override = held.reply
      return (reply) => {
        override = null
        held.release(reply ?? apiFake.ok(structuredClone(body)))
      }
    },
  }
}

// The server side of one card's merge window: the merge state read, the merge actions, and the AI list of the project.
import { apiFake, type RecordedRequest, type Reply, type ReplyInput, type RouteHandle } from '@testkit/network/apiFake'
import { MERGE_CLAUDE, MERGE_CODEX, MERGE_NODE, mergeWire } from '@testkit/seed/features/designer/inspector/features/merge/mergeWire'

/** A card with a flow of its own. The merge screens remember what they read per card, so no spec sees another spec's state. */
export interface MergeCard {
  readonly flow: string
  readonly node: string
  /** `GET` path of the card's merge state and `POST` path of its merge actions. */
  readonly readPath: string
  readonly actPath: string
}

let cardCount = 0

export function mergeCard(node: string = MERGE_NODE): MergeCard {
  cardCount += 1
  const flow = `flowgate.v02test.card${cardCount}`
  const readPath = `/api/v1/flows/${flow}/nodes/${node}/merge`
  return { flow, node, readPath, actPath: `${readPath}/actions` }
}

/** The reply of a merge state read or of an action; `over` replaces fields of `mergeWire`. */
export function mergeReply(over: Record<string, unknown> = {}): Reply {
  return apiFake.ok(mergeWire(over))
}

/** The refusal the server gives a merge action (the Graph envelope), with its status. */
export function mergeRefusal(code: string, message: string, status = 409): Reply {
  return apiFake.ok({ ok: false, error: { code, message, params: {} } }, status)
}

export interface MergeServer {
  /** Answer the next reads of the card with these (the last one repeats); a later call wins over an earlier one. */
  readWith(...replies: ReplyInput[]): RouteHandle
  /** The merge state reads of the card so far, in order. */
  reads(): RecordedRequest[]
  /** The bodies of the merge actions sent so far, in order. */
  actions(): unknown[]
}

/**
 * Register the card's routes. `reads` answer the state reads one after another (the last repeats), `acts` the actions.
 * An action with no reply set is an unexpected request and fails the test. The project's AI list answers with two AIs.
 */
export function mergeServer(card: MergeCard, reads: ReplyInput[], acts: ReplyInput[] = []): MergeServer {
  const readRoute = `GET ${card.readPath}`
  apiFake.on(readRoute, ...reads)
  if (acts.length) apiFake.on(`POST ${card.actPath}`, ...acts)
  apiFake.on('GET /api/v1/ai-invoke/providers', apiFake.ok({ providers: [MERGE_CLAUDE, MERGE_CODEX], default_provider_id: null }))
  return {
    readWith: (...replies) => apiFake.on(readRoute, ...replies),
    reads: () => apiFake.requests.filter((request) => request.method === 'GET' && request.path === card.readPath),
    actions: () => apiFake.requests.filter((request) => request.method === 'POST' && request.path === card.actPath).map((request) => request.body),
  }
}

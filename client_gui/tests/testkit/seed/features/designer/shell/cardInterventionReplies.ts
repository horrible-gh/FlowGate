// Serves the Graph Flow of the exhausted-review card scenario: its Canvas, its one run and the run command.
import { onTestFinished } from 'vitest'
import { setCurrentUser } from '@/core/auth/currentUser'
import { webLocksFake } from '@testkit/browser/webLocksFake'
import { accountRaw } from '@testkit/seed/features/ai/roleReplies'
import { apiFake } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { PROJECT_ACTIONS, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { flowCanvasBody } from '@testkit/seed/features/designer/flowCanvasReplies'
import { groupNode, serveShellProject } from '@testkit/seed/features/designer/shell/designerShellScreen'

type Raw = Record<string, unknown>

export const CARD_FLOW = 'p.ui.graph'
/** The reviewed card, whose review attempts are used up. */
export const CARD_A = 'gn_a'
/** The card after the reviewed one. */
export const CARD_B = 'gn_b'
const EXHAUSTED_REASON = 'review_not_passed:review_count_exhausted'
const TR_A = `${CARD_FLOW}.0001-TR`
let seq = 0

const nodeRun = (key: string, status: string, extra: Raw = {}): Raw => ({
  node_key: key, status, result_doc_id: key === CARD_A ? TR_A : null, ...extra,
})

function runBody(status: string, nodeRuns: Raw[], extra: Raw = {}): Raw {
  seq += 1
  return {
    run_id: 'run_1', flow_id: CARD_FLOW, revision_no: 1, status, mode: 'full', idle_reason: null,
    running_execution_count: 0, requested_execution_count: 0, execution_limit: 4, open_node_keys: [],
    last_event_seq: seq, pending_propagation_count: 0, pending_node_keys: [], node_runs: nodeRuns, ...extra,
  }
}

/** Idle run: the card's review attempts are used up and its last revision is not reviewed. */
export const exhaustedRun = (): Raw => runBody('idle', [
  nodeRun(CARD_A, 'review', { intervention: { kind: 'needs_intervention', reason: EXHAUSTED_REASON } }),
  nodeRun(CARD_B, 'pending'),
])

/** The command is going: the card is written and reviewed again. */
export const runningRun = (mode: string): Raw => runBody('running', [nodeRun(CARD_A, 'open', { stage: 'result' }), nodeRun(CARD_B, 'pending')], {
  mode, open_node_keys: [CARD_A], running_execution_count: 1, requested_execution_count: 1,
})

/** Full run finished: both cards done. */
export const completedRun = (): Raw => runBody('idle', [nodeRun(CARD_A, 'done'), nodeRun(CARD_B, 'done')], { idle_reason: 'completed' })

/** Step finished: the reviewed card is done, the card after it waits for the next command. */
export const stepDoneRun = (): Raw => runBody('idle', [nodeRun(CARD_A, 'done'), nodeRun(CARD_B, 'pending')], {
  mode: 'step', idle_reason: 'step_done', pending_propagation_count: 1, pending_node_keys: [CARD_B],
})

/** The server's one run, which the run read and the run command answer, and the start it gives a command. */
export const cardServer: { run: Raw | null; onStart: (mode: string) => Raw } = { run: null, onStart: () => exhaustedRun() }

function card(index: number, key: string, title: string, docId: string | null): Raw {
  return {
    node_key: key, identity_source: 'graph_node', origin: 'graph_revision', kind: 'task', doc_type: 'TR', title,
    state: 'done', position: { x: 260 * index, y: 0, source: 'auto' }, editable: { move: true, structure: false },
    document: docId
      ? { doc_id: docId, type_code: 'TR', seq: index + 1, title, doc_review_status: 'pending_review', status: 'open', supersedes: [] }
      : null,
    slot: null,
    graph_node: { node_type: 'document', label: title, palette_item_id: 'doc_tr', assignee: null, root_bound: false },
    node_run: null,
  }
}
const CARD_NODES = [card(0, CARD_A, '구현 레포트', TR_A), card(1, CARD_B, '후속 카드', null)]

/** The Graph Canvas as the server answers it now: the run block and each card's node run. */
export function graphCanvasNow(): Raw {
  const nodeRuns = (cardServer.run?.node_runs ?? []) as Raw[]
  return {
    ...flowCanvasBody(CARD_FLOW, 'graph'),
    projection: 'graph',
    edges: [],
    run: cardServer.run,
    nodes: CARD_NODES.map((node) => {
      const found = nodeRuns.find((item) => item.node_key === node.node_key)
      return {
        ...node,
        node_run: found ? { status: found.status, opened_at: null, finished_at: null, result_doc_id: found.result_doc_id ?? null } : null,
      }
    }),
  }
}

/** Register the shell's project reads, the Graph canvas, the run read and the run command. Call it before mounting. */
export function serveCardIntervention(): void {
  // The scenario serves the active project and its run; unrelated reads may be absent, not a network outage.
  apiFake.on('GET /api/v1/*', notFound())
  webLocksFake()
  signedIn()
  setCurrentUser({ username: 'tester', email: null, isAdmin: true })
  onTestFinished(() => setCurrentUser(null))
  apiFake.on('GET /api/v1/me/ai-roles', apiFake.ok(accountRaw(true)))
  apiFake.on('GET /api/v1/flows/:flow/runs/revision-adoption', apiFake.ok({ adoptable: true }))
  apiFake.on('GET /api/v1/projects/:project/capabilities', apiFake.ok({ capabilities: wireBlock(PROJECT_ACTIONS, 'role_admin') }))
  apiFake.on('GET /api/v1/flows/:flow/graph', apiFake.ok({ ok: true, ownership: { state: 'graph', graph_revision_no: 1, sequence_root_doc_id: null } }))
  apiFake.on('GET /api/v1/groups/:group/git/execution', apiFake.ok({ ok: true, result: {} }))
  cardServer.run = exhaustedRun()
  cardServer.onStart = () => exhaustedRun()
  serveShellProject({
    trees: {
      p: [
        groupNode({ id: 'project:p', parent_id: null, node_type: 'project', label: 'Project' }),
        groupNode({ id: 'module:p:ui', parent_id: 'project:p', node_type: 'module', label: 'ui', title: 'UI 개선' }),
        groupNode({ id: CARD_FLOW, parent_id: 'module:p:ui', node_type: 'group', label: 'Graph', number: '0001' }),
      ],
    },
  })
  apiFake.on('GET /api/v1/projects/:project/git/status', apiFake.ok({ ok: true, status: { enabled: false, slots: [] } }))
  apiFake.on('GET /api/v1/flows/:flow/canvas', () => apiFake.ok(graphCanvasNow()))
  apiFake.on('GET /api/v1/flows/:flow/runs/current', () => apiFake.ok({ ok: true, run: cardServer.run }))
  apiFake.on('POST /api/v1/flows/:flow/runs', (request) => {
    const mode = String((request.body as { mode?: string } | null)?.mode ?? 'full')
    cardServer.run = cardServer.onStart(mode)
    return apiFake.ok({ ok: true, run: cardServer.run })
  })
  apiFake.on('GET /api/v1/flows/:flow/archive', apiFake.ok({ ok: true, archived: false, eligible: false, reason: 'run_not_completed' }))
}

// Replies of a Graph Flow with one confirm gate: its Canvas node, the run with the gate state, the gate settings and a confirmed run.
import { graphCanvasBody } from '@testkit/seed/features/designer/center/canvas/approvalCanvasReplies'

export const GATE_FLOW = 'p.ui.graph'

/** The gate node the Canvas shows, waiting for the person's confirm. */
export const GATE_NODE = {
  node_key: 'gn_gate',
  identity_source: 'graph_node',
  origin: 'graph_revision',
  kind: 'approval',
  doc_type: null,
  title: '확인',
  document: null,
  graph_node: { node_type: 'gate', label: '확인', palette_item_id: 'gate', assignee: null, root_bound: false },
  node_run: { status: 'open', opened_at: null, finished_at: null, result_doc_id: null },
}

/** The Canvas read of the gate Flow. */
export const canvasOfGate = (): Record<string, unknown> => graphCanvasBody(GATE_FLOW, GATE_NODE)

/** The gate state of a node run; `can_decide` and the rest as the server sends them. */
export const gate = (extra: Record<string, unknown> = {}): Record<string, unknown> => ({
  can_decide: true, decision_in_progress: false, settings_locked: false, archived: false,
  recovery_reset_required: false, decision: null, job: null, recovery: null, ...extra,
})

/** A run of the gate Flow whose gate node has `status` and this gate state. */
export function runOf(status: string, gateState: Record<string, unknown>) {
  return {
    run_id: 'run_g', flow_id: GATE_FLOW, revision_no: 1, status: 'idle', idle_reason: 'waiting_confirm',
    open_node_keys: status === 'open' ? ['gn_gate'] : [], last_event_seq: 3, pending_propagation_count: 0,
    pending_node_keys: [],
    node_runs: [{ node_key: 'gn_gate', status, attempt_id: 'att_1', node_running: false, gate: gateState }],
  }
}

const field = (value: unknown) => ({ value, stored: value !== null, default: null, choices: null })

/** The gate settings read: settings version 3, nothing locked. */
export const GATE_SETTINGS = {
  ok: true, flow_id: GATE_FLOW, node_key: 'gn_gate', card_kind: 'check', locked: false, settings_version: 3,
  fields: {
    archive: field(false), merge_mode: field(null), merge_target: field(null), merge_target_branch: field(null),
    push: field(false), keep_branch: field(false),
  },
  merge_target_options: ['main'], default_target_branch: 'main',
}

/** The run after a confirm: the gate is done and its decision is confirmed. */
export const CONFIRMED_RUN = runOf('done', gate({
  can_decide: false, settings_locked: true, decision: {
    decision_id: 'd1', attempt_id: 'att_1', result: 'confirmed', status: 'succeeded', archived: false,
    archive_id: null, actor_user_id: 'kim', completed_at: '2026-11-12T09:00:00Z', comment: null, effects: [],
  },
}))

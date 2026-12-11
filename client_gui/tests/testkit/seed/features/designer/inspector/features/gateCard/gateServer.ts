// One gate card as the server and the screen hold it: its run with the gate facts, check settings, decision calls and the gate parts mounted together.
import { DOMWrapper, type VueWrapper } from '@vue/test-utils'
import { defineComponent, h, type Component } from 'vue'
import type { FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'
import DesignerInspector from '@/features/designer/inspector/DesignerInspector.vue'
import GateActions from '@/features/designer/inspector/features/gateCard/GateActions.vue'
import GateSlots from '@/features/designer/inspector/features/gateCard/GateSlots.vue'
import { useGateDecision } from '@/features/designer/inspector/features/gateCard/useGateDecision'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type RecordedRequest, type ReplyInput } from '@testkit/network/apiFake'
import {
  GRAPH_GATE_NODE,
  GRAPH_GRAPH,
  GRAPH_TEST_NODE,
  installInspectorFeatureMessages,
  selectionOf,
  targetOf,
} from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

type Raw = Record<string, unknown>

export const RUN_READ_ROUTE = 'GET /api/v1/flows/:flow/runs/current'
export const SETTINGS_READ_ROUTE = 'GET /api/v1/flows/:flow/nodes/:node/settings'
export const SETTINGS_WRITE_ROUTE = 'PATCH /api/v1/flows/:flow/nodes/:node/settings'
export const DECISION_ROUTE = 'POST /api/v1/runs/:run/nodes/:node/gate-decision'
export const CANCEL_ROUTE = 'POST /api/v1/runs/:run/nodes/:node/gate-cancel'

/** The ids one gate card runs under. */
export interface GateIds {
  runId: string
  nodeKey: string
  attemptId: string
}

/** The gate facts of a run row as the server sends them; `extra` replaces any field. */
export function gateBody(extra: Raw = {}): Raw {
  return {
    can_decide: false,
    decision_in_progress: false,
    settings_locked: false,
    archived: false,
    recovery_reset_required: false,
    decision: null,
    job: null,
    recovery: null,
    ...extra,
  }
}

/** A completed decision receipt of one attempt. */
export function gateReceipt(attemptId: string | null, archived = true): Raw {
  return {
    decision_id: 'd1',
    attempt_id: attemptId,
    result: 'confirmed',
    status: 'succeeded',
    archived,
    archive_id: archived ? 'a1' : null,
    actor_user_id: 'kim',
    completed_at: '2026-10-24T12:00:00Z',
    comment: 'reviewed',
    effects: [],
  }
}

/** The run of a gate: the node in `status` of a run in `runStatus`; the gate can decide while it is open in a running or idle run. */
export function gateRun(ids: GateIds, status = 'open', runStatus = 'idle', extra: Raw = {}): Raw {
  return {
    run_id: ids.runId,
    status: runStatus,
    node_runs: [{
      node_key: ids.nodeKey,
      status,
      attempt_id: ids.attemptId,
      gate: gateBody({ can_decide: status === 'open' && ['running', 'idle'].includes(runStatus), ...extra }),
    }],
  }
}

/** The run after a cancel: the node is back to pending with no attempt and the canceled receipt. */
export function canceledRun(ids: GateIds): Raw {
  return {
    run_id: ids.runId,
    status: 'idle',
    idle_reason: 'stopped',
    node_runs: [{
      node_key: ids.nodeKey,
      status: 'pending',
      attempt_id: null,
      gate: gateBody({ can_cancel: false, decision: { ...gateReceipt(ids.attemptId, false), status: 'canceled', result: 'canceled' } }),
    }],
  }
}

/** One card setting field as the settings read sends it. */
export function checkField(value: unknown): Raw {
  return { value, stored: value !== null, default: null, choices: null }
}

/** The settings of a check card at version 3: nothing stored, the targets `main` and `release`, the lookup confirmed. */
export function checkSettingsRaw(): Raw {
  const entry = { branch: 'main', checked: true, error: null, unmerge_supported: true, warnings: [] }
  return {
    card_kind: 'check',
    locked: false,
    settings_version: 3,
    fields: {
      auto_approve: checkField(false),
      merge_mode: checkField(null),
      merge_target_branch: checkField(null),
      push: checkField(false),
      keep_branch: checkField(false),
    },
    merge_target_options: ['main', 'release'],
    default_target_branch: 'main',
    merge_target_state: { status: 'ok', code: null, reason: null, current: entry, default: entry },
  }
}

export interface GateServer {
  /** The selection of the gate Node; its id is its own, because the gate resources are shared per Flow and Node. */
  selection: FlowGraphSelection
  /** The target of that selection, with no read-only view. */
  target: InspectorTarget
  ids: GateIds
  /** The fake project event stream; `mountGate` opens each new connection once. */
  events: ProjectEventFrames
  /** The run the server holds now (what the run read and the next decision answer). */
  run: Raw
  /** The check settings the server holds now. */
  settings: Raw
  /** Replace the run with this gate in `status` of a run in `runStatus`; answers the new run. */
  setGate: (status?: string, runStatus?: string, extra?: Raw) => Raw
  /** A new attempt of the gate node (null: none). */
  setAttempt: (attemptId: string | null) => void
  /** The gate node of the held run as the screen reads it. */
  node: () => { status: string; attemptId: string | null; gate: never }
  /** The value of one settings field the server holds. */
  fieldValue: (name: string) => unknown
  /** Reply inputs to put back after a one-off reply: `apiFake.on(route, oneOff, server.answerRun)`. */
  answerRun: ReplyInput
  answerSettings: ReplyInput
  /** Takes the written field, raises the settings version and answers the whole settings. */
  answerWrite: ReplyInput
  /** A decision reply: the run becomes `next()` and is answered. */
  decided: (next: () => Raw) => ReplyInput
  /** The requests the server received, oldest first. */
  requests: {
    runs: () => RecordedRequest[]
    settingsReads: () => RecordedRequest[]
    writes: () => RecordedRequest[]
    decisions: () => RecordedRequest[]
    cancels: () => RecordedRequest[]
  }
}

const only = (method: string, tail: RegExp) => (): RecordedRequest[] =>
  apiFake.requests.filter((request) => request.method === method && tail.test(request.path))

let issued = 0

/**
 * Answer the run read, the settings read and write, the decision and the cancel of one open gate in an idle run.
 * By default a decision confirms and archives the gate, and a cancel puts the node back to pending. Register a route again
 * after calling this to answer otherwise; the reads of every other path are answered "not found".
 */
export function gateServer(): GateServer {
  installInspectorFeatureMessages()
  answerReadsNotFound()
  issued += 1
  const ids: GateIds = { runId: `run_${issued}`, nodeKey: `gate_${issued}`, attemptId: `attempt_${issued}` }
  const node = { ...GRAPH_GATE_NODE, id: ids.nodeKey }
  const graph = {
    ...GRAPH_GRAPH,
    nodes: [GRAPH_TEST_NODE, node],
    edges: [{ id: 'e1', source: GRAPH_TEST_NODE.id, target: node.id, edgeClass: 'execution' as const }],
  }
  const selection = selectionOf(graph, node.id)
  const server: GateServer = {
    selection,
    target: { ...targetOf(selection), readOnly: null },
    ids,
    events: projectEventFrames(),
    run: gateRun(ids),
    settings: checkSettingsRaw(),
    setGate: (status = 'open', runStatus = 'idle', extra = {}) => {
      server.run = gateRun(ids, status, runStatus, extra)
      return server.run
    },
    setAttempt: (attemptId) => {
      const [row] = server.run.node_runs as Raw[]
      server.run = { ...server.run, node_runs: [{ ...row, attempt_id: attemptId }] }
    },
    node: () => {
      const [row] = server.run.node_runs as Raw[]
      return { status: row!.status as string, attemptId: row!.attempt_id as string | null, gate: row!.gate as never }
    },
    fieldValue: (name) => (server.settings.fields as Record<string, { value: unknown }>)[name]?.value,
    answerRun: () => apiFake.ok({ run: structuredClone(server.run) }),
    answerSettings: () => apiFake.ok(structuredClone(server.settings)),
    answerWrite: (request) => {
      const { field, value } = request.body as { field: string; value: unknown }
      server.settings = {
        ...server.settings,
        settings_version: (server.settings.settings_version as number) + 1,
        fields: { ...(server.settings.fields as Raw), [field]: checkField(value) },
      }
      return apiFake.ok(structuredClone(server.settings))
    },
    decided: (next) => () => {
      server.run = next()
      return apiFake.ok({ run: structuredClone(server.run) })
    },
    requests: {
      runs: only('GET', /\/runs\/current$/),
      settingsReads: only('GET', /\/nodes\/[^/]+\/settings$/),
      writes: only('PATCH', /\/nodes\/[^/]+\/settings$/),
      decisions: only('POST', /\/gate-decision$/),
      cancels: only('POST', /\/gate-cancel$/),
    },
  }
  apiFake.on(RUN_READ_ROUTE, server.answerRun)
  apiFake.on(SETTINGS_READ_ROUTE, server.answerSettings)
  apiFake.on(SETTINGS_WRITE_ROUTE, server.answerWrite)
  apiFake.on(DECISION_ROUTE, server.decided(() => gateRun(ids, 'done', 'idle', { decision: gateReceipt(ids.attemptId), archived: true })))
  apiFake.on(CANCEL_ROUTE, server.decided(() => canceledRun(ids)))
  return server
}

/** The decision bar and the result box of one gate sharing one decision state, as the Inspector draws them. */
export const GateView = defineComponent({
  props: { target: { type: Object, required: true } },
  setup(props) {
    const state = useGateDecision(() => props.target as InspectorTarget)
    return () => h('div', [
      h(GateActions, { target: props.target as InspectorTarget, state }),
      h(GateSlots, { target: props.target as InspectorTarget, state }),
    ])
  },
})

async function openOn(server: GateServer, component: Component, props: Record<string, unknown>): Promise<VueWrapper> {
  const { wrapper } = await mountApp(component, { props })
  // Only a connection that is still connecting is opened: opening an open one again would look like a reconnect.
  server.events.connections().filter((connection) => connection.readyState === 0).forEach((connection) => connection.open())
  await settle(2)
  return wrapper
}

/** Mount a gate part (default: `GateView`) on the gate's target, open the event stream and wait for the first reads. `props` replaces the target. */
export function mountGate(server: GateServer, component: Component = GateView, props: Record<string, unknown> = {}): Promise<VueWrapper> {
  return openOn(server, component, { target: server.target, ...props })
}

/** Mount the whole Inspector frame on the gate's selection and wait for the first reads. */
export function mountGateFrame(server: GateServer): Promise<VueWrapper> {
  return openOn(server, DesignerInspector, { selection: server.selection })
}

/** Whether a confirmation dialog is drawn (it is drawn outside the component, in the document body). */
export function dialogOpen(): boolean {
  return document.body.querySelector('.ui-confirm-actions') !== null
}

/** The title of the confirmation dialog that is drawn, or null. */
export function dialogTitle(): string | null {
  return document.body.querySelector('.ui-confirm-title')?.textContent ?? null
}

/** One of the two buttons of the confirmation dialog that is drawn, by its label. */
export function dialogButton(label: string): DOMWrapper<HTMLButtonElement> {
  const buttons = [...document.body.querySelectorAll<HTMLButtonElement>('.ui-confirm-actions button')]
  const button = buttons.find((candidate) => candidate.textContent?.trim() === label)
  if (!button) throw new Error(`no confirmation button "${label}"`)
  return new DOMWrapper(button)
}

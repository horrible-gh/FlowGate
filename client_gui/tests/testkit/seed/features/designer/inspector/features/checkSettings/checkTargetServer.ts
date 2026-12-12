// One check card's merge target and push settings as the server holds them (answered through apiFake) and the card mounted with its gate context.
import { defineComponent, h, shallowRef } from 'vue'
import type { VueWrapper } from '@vue/test-utils'
import { expect } from 'vitest'
import { CANVAS_CLIENT_ID } from '@shared/canvasClient'
import CheckSettings from '@/features/designer/inspector/features/checkSettings/CheckSettings.vue'
import { useGateContext } from '@/features/designer/inspector/features/gateCard/useGateContext'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { installInspectorFeatureMessages, SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { settle } from '@testkit/time/settle'

type Raw = Record<string, any>
export type GateRef = ReturnType<typeof useGateContext>
export type Step = (request: RecordedRequest) => Reply
export type LookupFailure = 'timeout' | 'failed'

/** The candidates a successful lookup confirms; the default settings carry the same list. */
export const CHECK_TARGET_LIST = ['feature/v0.2.0', 'main', 'release/local']

/** The lookup entry of a candidate nothing was checked for. */
export const UNCHECKED = { checked: false, error: null, unmerge_supported: null, warnings: [] }

export function checkField(value: unknown, stored = false) {
  return { value, stored, default: null, choices: null }
}

export function mergeEntry(branch: string | null, extra: Raw = {}) {
  return { branch, checked: true, error: null, unmerge_supported: false, warnings: ['unmerge_unsupported_for_non_base_target'], ...extra }
}

/** The server's refusal of a write or a decision: a 409 with the error code and its params. */
export function refusalReply(code: string, reason?: string): Reply {
  return httpError(409, { error: { code, params: { reason } } })
}

export interface CheckTargetServer {
  target: InspectorTarget
  /** The card settings the server holds now, in the read shape. */
  raw: Raw
  /** The Flow run the server holds now. */
  current: Raw
  /** Every read of this path fails with a server error; null answers normally. */
  failRead: 'settings' | 'runs/current' | null
  /** The lookup state the server gives after each write; null judges the write from the options. */
  failing: LookupFailure | null
  targets: (selected: string | null) => void
  lookupFails: (status: LookupFailure, workBase?: string) => void
  lookupSucceeds: (options?: readonly string[]) => void
  storedTarget: () => string | null
  /** Answers the next settings write with `step` instead of applying it. */
  queueWrite: (step: Step) => void
  /** Answers the next settings read with `step`. */
  queueRead: (step: Step) => void
  /** Answers the next gate decision with `step`. */
  queueDecision: (step: Step) => void
  /** Holds the next settings read as it stands when sent; the returned function releases it. */
  holdNextRead: () => () => void
  /** Applies the next settings write when sent and holds its answer; the returned function releases it. */
  holdNextWrite: () => () => void
  reads: () => RecordedRequest[]
  writes: () => RecordedRequest[]
  decisions: () => RecordedRequest[]
}

let created = 0

/** The server of one check card: its settings, its run and its gate decision, answered through apiFake. */
export function checkTargetServer(): CheckTargetServer {
  installInspectorFeatureMessages()
  created += 1
  const target: InspectorTarget = { ...targetOf(SELECTIONS.graphGate), nodeId: `checkTarget_${created}`, readOnly: null }
  const raw: Raw = {
    card_kind: 'check',
    settings_version: 6,
    locked: false,
    fields: {
      archive: checkField(false),
      merge_mode: checkField('merge'),
      merge_target: checkField(null),
      merge_target_branch: checkField(null),
      push: checkField(false),
      keep_branch: checkField(false),
    },
    merge_target_options: [...CHECK_TARGET_LIST],
    default_target_branch: 'feature/v0.2.0',
    push_remote_check_required: false,
  }
  const current: Raw = {
    run_id: `checkRun_${created}`,
    status: 'idle',
    node_runs: [{
      node_key: target.nodeId,
      status: 'open',
      attempt_id: `checkAttempt_${created}`,
      gate: { can_decide: true, settings_locked: false, decision_in_progress: false, decision: null, job: null, recovery: null },
    }],
  }
  const steps = { write: [] as Step[], read: [] as Step[], decision: [] as Step[] }
  const armed = { write: false, read: false }
  const released: { write: (() => void) | null; read: (() => void) | null } = { write: null, read: null }

  function holdAnswer(kind: 'write' | 'read', answer: Reply): Reply {
    const gate = apiFake.hold()
    released[kind] = () => gate.release(answer)
    return gate.reply
  }

  function applyWrite(request: RecordedRequest): Reply {
    const body = request.body as { field: string; value: unknown; expected_settings_version: number }
    expect(body.expected_settings_version).toBe(raw.settings_version)
    raw.fields[body.field] = checkField(body.value, body.value !== null)
    if (body.field === 'push' && body.value === true) {
      raw.fields.merge_target = checkField('origin', true)
      raw.push_remote_check_required = false
    }
    raw.settings_version++
    if (server.failing) server.lookupFails(server.failing)
    else server.targets(raw.fields.merge_target_branch.value)
    return apiFake.ok(structuredClone(raw))
  }

  function readSettings(request: RecordedRequest): Reply {
    if (server.failRead === 'settings') return httpError(500)
    const step = steps.read.shift()
    if (step) return step(request)
    if (armed.read) {
      armed.read = false
      return holdAnswer('read', apiFake.ok(structuredClone(raw)))
    }
    return apiFake.ok(structuredClone(raw))
  }

  function writeSettings(request: RecordedRequest): Reply {
    const step = steps.write.shift()
    if (step) return step(request)
    const answer = applyWrite(request)
    if (armed.write) {
      armed.write = false
      return holdAnswer('write', answer)
    }
    return answer
  }

  apiFake.on('GET /api/v1/*', apiFake.ok({}))
  apiFake.on('GET /api/v1/flows/:flow/nodes/:node/settings', readSettings)
  apiFake.on('GET /api/v1/flows/:flow/runs/current', () => (server.failRead === 'runs/current'
    ? httpError(500)
    : apiFake.ok({ run: structuredClone(current) })))
  apiFake.on('PATCH /api/v1/flows/:flow/nodes/:node/settings', writeSettings)
  apiFake.on('POST /api/v1/runs/:run/nodes/:node/gate-decision', (request) => {
    const step = steps.decision.shift()
    return step ? step(request) : apiFake.ok({ run: structuredClone(current) })
  })

  const server: CheckTargetServer = {
    target,
    raw,
    current,
    failRead: null,
    failing: null,
    targets(selected) {
      raw.merge_target_state = {
        status: raw.merge_target_options.length ? 'ok' : 'empty',
        code: null,
        reason: null,
        current: mergeEntry(selected ?? raw.default_target_branch, { inherited: selected === null }),
        default: mergeEntry(raw.default_target_branch),
      }
    },
    lookupFails(status, workBase = raw.default_target_branch) {
      raw.merge_target_options = []
      raw.default_target_branch = workBase
      raw.merge_target_state = {
        status,
        code: status === 'timeout' ? 'merge_target_options_timeout' : 'merge_target_options_unavailable',
        reason: status === 'timeout' ? null : 'probe_failed',
        current: mergeEntry(server.storedTarget() ?? workBase, UNCHECKED),
        default: mergeEntry(workBase, UNCHECKED),
      }
    },
    lookupSucceeds(options = CHECK_TARGET_LIST) {
      raw.merge_target_options = [...options]
      server.targets(server.storedTarget())
    },
    storedTarget: () => (raw.fields.merge_target_branch.stored ? raw.fields.merge_target_branch.value as string : null),
    queueWrite: (step) => { steps.write.push(step) },
    queueRead: (step) => { steps.read.push(step) },
    queueDecision: (step) => { steps.decision.push(step) },
    holdNextRead: () => { armed.read = true; return () => released.read?.() },
    holdNextWrite: () => { armed.write = true; return () => released.write?.() },
    reads: () => apiFake.requests.filter((request) => request.method === 'GET' && request.path.endsWith('/settings')),
    writes: () => apiFake.requests.filter((request) => request.method === 'PATCH' && request.path.endsWith('/settings')),
    decisions: () => apiFake.requests.filter((request) => request.method === 'POST' && request.path.endsWith('/gate-decision')),
  }
  server.targets(server.storedTarget())
  return server
}

/** Mounts the check card on the target through a host that keeps its gate context, and waits for the first reads. */
export async function mountCheck(target: () => InspectorTarget): Promise<{ w: VueWrapper; context: GateRef }> {
  const box: { context?: GateRef } = {}
  const Host = defineComponent({
    setup() {
      box.context = useGateContext(target)
      return () => h(CheckSettings, { target: target() })
    },
  })
  const { wrapper } = await mountApp(Host)
  await settle()
  return { w: wrapper, context: box.context! }
}

/** Mounts the card on a selection that can be moved to another node or Flow and back, with its kept gate context. */
export async function switchableCheck(server: CheckTargetServer, key: 'nodeId' | 'flowId') {
  const first = server.target
  const shown = shallowRef<InspectorTarget>(first)
  const { w, context } = await mountCheck(() => shown.value)
  const other = key === 'nodeId' ? { ...first, nodeId: `${first.nodeId}_other` } : { ...first, flowId: `${first.flowId}_other` }
  return { w, kept: context.value!, away: () => { shown.value = other }, back: () => { shown.value = first } }
}

export const optionNames = (w: VueWrapper) => w.findAll('[data-test="check-settings-target"] option').map((option) => option.text())
export const selected = (w: VueWrapper) => (w.get('[data-test="check-settings-target"]').element as HTMLSelectElement).value
export const control = (w: VueWrapper) => w.get('[data-test="check-settings-target"]')
export const refresh = (w: VueWrapper) => w.get('[data-test="check-settings-refresh"]')

export async function reread(context: GateRef) {
  await context.value!.reload()
  await settle()
}

/** The last settings write sent the body, with the canvas client id. */
export function expectLastWrite(server: CheckTargetServer, body: Raw) {
  const last = server.writes().at(-1)
  expect(last?.body).toEqual(body)
  expect(last?.headers['x-canvas-client-id']).toBe(CANVAS_CLIENT_ID)
}

/** Only the saved name is listed, unverified; the control stays open with the lookup status and the refresh. */
export function expectNothingKept(server: CheckTargetServer, w: VueWrapper, name: string) {
  const names = [...new Set([server.storedTarget(), server.raw.default_target_branch].filter((n): n is string => !!n))]
  expect(optionNames(w)).toEqual(names.map((n) => `${n} (미검증)`))
  expect(control(w).attributes('disabled')).toBeUndefined()
  expect(selected(w)).toBe(name)
  expect(w.find('[data-test="check-settings-target-display"]').exists()).toBe(false)
  expect(w.find('[data-test="check-settings-target-state"]').exists()).toBe(true)
  expect(refresh(w).attributes('disabled')).toBeUndefined()
}

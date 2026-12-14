// The verification line in the Inspector: drawn only while the server says so, [force stop] / [cancel] confirmed in place,
// [stopped] / [cancelled] shown briefly, refusals read again, and the reads paced by the server's times.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, effectScope, h, ref } from 'vue'
import DesignerInspector from '@/features/designer/inspector/DesignerInspector.vue'
import verificationRegistration from '@/features/designer/inspector/features/verification/register'
import {
  OPEN_CARD_EVENT,
  VERIFICATION_FEEDBACK_MS,
  VERIFICATION_IDLE_POLL_MS,
  VERIFICATION_SHOWN_POLL_MS,
} from '@/features/designer/inspector/features/verification/verificationModel'
import { resetVerificationAnswers, useVerificationVisible } from '@/features/designer/inspector/features/verification/useVerification'
import { createInspectorRegistry } from '@/features/designer/inspector/inspectorRegistry'
import { toInspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import InspectorSlotRow from '@/features/designer/inspector/parts/InspectorSlotRow.vue'
import type { FlowGraph, FlowGraphNode, FlowGraphNodeRun, FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import i18n from '@shared/i18n'

installInspectorFeatureMessages()

const t = (key: string, params: Record<string, unknown> = {}) => i18n.global.t(key, params)
const k = (key: string) => `gui.inspector.verification.${key}`
const FLOW = 'flow_verify_row'
const PATH = `/api/v1/flows/${FLOW}/nodes/gn_4/self-check`
const ACT = `POST ${PATH}/runs/:run/:action`

function node(id: string, run: Partial<FlowGraphNodeRun> | null): FlowGraphNode {
  return {
    id, kind: 'task', title: '알림 큐 분리', state: 'in_progress', docType: 'T', x: 0, y: 0,
    definition: { nodeType: 'document', docType: 'T', paletteItemId: 'doc_t', label: '알림 큐 분리', assignee: null, rootBound: false },
    document: null, slot: null,
    nodeRun: run ? { status: 'running', openedAt: null, finishedAt: null, resultDocId: null, attemptId: 'att_1', ...run } : null,
  }
}
function selection(run: Partial<FlowGraphNodeRun> | null = {}, id = 'gn_4'): FlowGraphSelection {
  const graph: FlowGraph = { flowId: FLOW, nodes: [node(id, run)], edges: [], ownership: 'graph', draft: null, viewMode: 'revision' }
  return { projectId: 'flowgate', graph, node: graph.nodes[0] }
}
const runRaw = (over: Record<string, unknown> = {}) => ({
  self_check_run_id: 'scr_1', status: 'running', started_at: '2026-11-19T08:42:00Z', enqueued_at: '2026-11-19T08:41:00Z',
  finished_at: null, show_at: '2026-11-19T08:46:00Z', elapsed_seconds: 300, ...over,
})
const raw = (over: Record<string, unknown> = {}) => ({
  flow_id: FLOW, node_key: 'gn_4', visible: true, state: 'overdue', run: runRaw(), blocker: null, actions: ['force_stop'], ...over,
})
const hidden = (over: Record<string, unknown> = {}) => raw({ visible: false, state: 'hidden', run: null, actions: [], ...over })
const waiting = (blocker: Record<string, unknown> = {}) => raw({
  state: 'waiting', run: runRaw({ self_check_run_id: 'scr_w', status: 'queued', started_at: null, show_at: null, elapsed_seconds: null }),
  blocker: { ...runRaw({ self_check_run_id: 'scr_h' }), flow_id: FLOW, node_key: 'gn_2', label: '3. 알림 큐 분리', project_id: 'flowgate', ...blocker },
  actions: ['cancel_waiting'],
})
/** The server's answer to the line: the envelope the reader takes. */
const answer = (body: Record<string, unknown>) => apiFake.ok({ ok: true, verification: body })

const SlotRows = defineComponent({ setup: () => () => h('div', ['지시서', '레포트'].map((name) => h(InspectorSlotRow, { name, state: { label: '승인됨', tone: 'success' } }))) })
const Memo = defineComponent({ setup: () => () => h('p', { 'data-test': 'memo-stub' }, 'memo') })
const fixture = createInspectorRegistry({
  './features/taskCard/register.ts': { default: { key: 'taskCard', order: 403, cardKinds: ['task'], requiresDocument: false, tab: { key: 'documents', component: SlotRows }, messages: { ko: {}, en: {}, ja: {} } } },
  './features/cardMemo/register.ts': { default: { key: 'cardMemo', order: 580, requiresDocument: false, tab: { key: 'documents', component: Memo }, messages: { ko: {}, en: {}, ja: {} } } },
  './features/verification/register.ts': { default: verificationRegistration },
})

const wrappers: Array<{ unmount: () => void }> = []
// Fallback routes must be registered before the scenario's exact verification response.
beforeEach(() => { answerReadsNotFound() })

async function mountRow(run: Partial<FlowGraphNodeRun> | null = {}, ownership = 'graph', locale: 'ko' | 'en' | 'ja' = 'ko') {
  const picked = selection(run)
  ;(picked.graph as { ownership: string }).ownership = ownership
  const { wrapper } = await mountApp(DesignerInspector, { props: { selection: picked, registry: fixture }, locale })
  wrappers.push(wrapper)
  await settle(2)
  return wrapper
}
/** One Frame at a time: the answers are shared per card. */
function unmountAll(): void {
  wrappers.splice(0).forEach((w) => w.unmount())
  resetVerificationAnswers()
}
type Found = { find: (s: string) => any; findAll: (s: string) => any[]; findComponent?: unknown }
const q = (w: Found, test: string) => w.find(`[data-test="${test}"]`)
const badge = (w: Found) => w.find('[data-test="verification-row"] [data-test="inspector-slot-state"]')
const buttons = (w: Found) => w.findAll('[data-test="verification-row"] button:not([data-test="inspector-slot-name"])').map((b) => b.attributes('data-test'))
const sections = (w: Found) => w.findAll('[data-test="designer-inspector-section"]').map((s) => s.attributes('data-key'))

afterEach(() => {
  wrappers.splice(0).forEach((w) => w.unmount())
  resetVerificationAnswers()
})

describe('the line', () => {
  it('draws nothing while hidden', async () => {
    const read = apiFake.on(`GET ${PATH}`, answer(hidden()))
    const w = await mountRow()
    expect(read.requests.map((request) => request.path)).toContain(PATH)
    expect(q(w, 'verification-row').exists()).toBe(false)
    // A hidden line leaves no section (no gap between the card's lines and its memos).
    expect(sections(w)).toEqual(['taskCard', 'cardMemo'])
  })

  it('a draft Flow runs nothing: no line and no read', async () => {
    const read = apiFake.on(`GET ${PATH}`, answer(raw()))
    const w = await mountRow({}, 'unassigned')
    expect(read.requests).toHaveLength(0)
    expect(sections(w)).toEqual(['taskCard', 'cardMemo'])
  })

  it('timed out: name, badge with times in its tooltip, [force stop] confirmed in place, then stopped and hidden', async () => {
    const clock = fakeClock()
    try {
      apiFake.on(`GET ${PATH}`, answer(raw()))
      const w = await mountRow()
      const row = q(w, 'verification-row')
      expect(row.attributes('data-state')).toBe('overdue')
      expect(row.find('[data-test="inspector-slot-name"]').text()).toBe(t(k('name')))
      expect(badge(w).text()).toBe(t(k('state.overdue')))
      expect(badge(w).attributes('title')).toMatch(new RegExp(`^${t(k('state.overdue'))} · \\d{2}:\\d{2} · 5:00$`))
      expect(row.classes()).toContain('is-danger')
      // No sentence in the line: only name, badge and buttons.
      expect(row.find('[data-test="inspector-slot-summary"]').exists()).toBe(false)
      expect(buttons(w)).toEqual(['verification-force_stop'])
      expect(q(w, 'verification-force_stop').text()).toBe(t(k('button.force_stop')))
      expect(q(w, 'verification-force_stop').attributes('title')).toBe(t(k('hint.force_stop')))

      const act = apiFake.on(ACT, answer(raw({ state: 'stopped', actions: [], run: runRaw({ status: 'cancelled', finished_at: '2026-11-19T08:48:00Z' }) })))
      await q(w, 'verification-force_stop').trigger('click')
      await settle(2)
      expect(buttons(w)).toEqual(['verification-confirm', 'verification-dismiss'])
      expect(act.requests).toHaveLength(0)
      await q(w, 'verification-dismiss').trigger('click')
      await settle(2)
      expect(buttons(w)).toEqual(['verification-force_stop'])

      await q(w, 'verification-force_stop').trigger('click')
      await q(w, 'verification-confirm').trigger('click')
      await waitUntil(() => act.requests.length === 1)
      await settle(2)
      expect(act.requests[0]!.path).toBe(`${PATH}/runs/scr_1/force-stop`)
      expect(badge(w).text()).toBe(t(k('state.stopped')))
      expect(buttons(w)).toEqual([])

      const read = apiFake.on(`GET ${PATH}`, answer(hidden()))
      const reads = read.requests.length
      await clock.advance(VERIFICATION_FEEDBACK_MS)
      await settle(2)
      expect(read.requests.length).toBe(reads + 1)
      expect(q(w, 'verification-row').exists()).toBe(false)
    } finally {
      clock.restore()
    }
  })

  it('a stop that leaves processes: stop failed and [retry stop] without asking again', async () => {
    apiFake.on(`GET ${PATH}`, answer(raw()))
    const w = await mountRow()
    apiFake.on(ACT, answer(raw({ state: 'stop_failed' })))
    await q(w, 'verification-force_stop').trigger('click')
    await q(w, 'verification-confirm').trigger('click')
    await settle(2)
    expect(badge(w).text()).toBe(t(k('state.stop_failed')))
    // A server without `stop_reason` / `mark_ended` (before the stop-reason change): the line as before.
    expect(q(w, 'verification-reason').exists()).toBe(false)
    expect(buttons(w)).toEqual(['verification-retry_stop'])
    expect(q(w, 'verification-retry_stop').text()).toBe(t(k('button.retry_stop')))
    const retry = apiFake.on(ACT, answer(raw({ state: 'stop_failed' })))
    await q(w, 'verification-retry_stop').trigger('click')
    await settle(2)
    expect(retry.requests).toHaveLength(1)
    expect(retry.requests[0]!.path).toBe(`${PATH}/runs/scr_1/force-stop`)
  })

  it('waiting: [go] selects the card ahead in the same Flow, [cancel] confirmed cancels this card\'s own request', async () => {
    apiFake.on(`GET ${PATH}`, answer(waiting()))
    const w = await mountRow()
    expect(badge(w).text()).toBe(t(k('state.waiting')))
    expect(badge(w).attributes('title')).toContain(t(k('ahead'), { label: '3. 알림 큐 분리' }))
    expect(q(w, 'verification-row').classes()).toContain('is-focus')
    expect(buttons(w)).toEqual(['verification-go', 'verification-cancel_waiting'])
    expect(q(w, 'verification-go').attributes('aria-label')).toBe(t(k('go'), { label: '3. 알림 큐 분리' }))
    await q(w, 'verification-go').trigger('click')
    expect(w.emitted('host')).toContainEqual([{ kind: 'select-node', nodeId: 'gn_2' }])

    const cancel = apiFake.on(ACT, answer(raw({ state: 'cancelled', actions: [], run: runRaw({ self_check_run_id: 'scr_w', status: 'cancelled' }) })))
    await q(w, 'verification-cancel_waiting').trigger('click')
    expect(buttons(w)).toEqual(['verification-confirm', 'verification-dismiss'])
    await q(w, 'verification-confirm').trigger('click')
    await waitUntil(() => cancel.requests.length === 1)
    await settle(2)
    expect(cancel.requests[0]!.path).toBe(`${PATH}/runs/scr_w/cancel-waiting`)
    expect(badge(w).text()).toBe(t(k('state.cancelled')))
  })

  it('[go] to another Flow of the project asks the Designer; another project has no [go]', async () => {
    const heard: Array<Event> = []
    const listener = (event: Event) => { heard.push(event) }
    window.addEventListener(OPEN_CARD_EVENT, listener)
    try {
      apiFake.on(`GET ${PATH}`, answer(waiting({ flow_id: 'flow_verify_other' })))
      const w = await mountRow()
      await q(w, 'verification-go').trigger('click')
      expect(w.emitted('host') ?? []).not.toContainEqual([expect.objectContaining({ kind: 'select-node' })])
      expect(heard).toHaveLength(1)
      expect((heard[0] as CustomEvent).detail).toEqual({ projectId: 'flowgate', flowId: 'flow_verify_other', nodeKey: 'gn_2' })
    } finally {
      window.removeEventListener(OPEN_CARD_EVENT, listener)
    }

    unmountAll()
    apiFake.on(`GET ${PATH}`, answer(waiting({ flow_id: 'x.flow', project_id: 'x' })))
    const other = await mountRow()
    expect(buttons(other)).toEqual(['verification-cancel_waiting'])
    unmountAll()
    apiFake.on(`GET ${PATH}`, answer({ ...waiting(), blocker: null }))
    const unseen = await mountRow()
    expect(buttons(unseen)).toEqual(['verification-cancel_waiting'])
  })

  it('a cancel refused because the request started reads the line again', async () => {
    const read = apiFake.on(`GET ${PATH}`, answer(waiting()), answer(raw()))
    apiFake.on(ACT, httpError(409, { ok: false, error: { code: 'selfcheck_not_waiting', message: 'started' } }))
    const w = await mountRow()
    await q(w, 'verification-cancel_waiting').trigger('click')
    await q(w, 'verification-confirm').trigger('click')
    await waitUntil(() => read.requests.length === 2)
    await settle(2)
    expect(read.requests).toHaveLength(2)
    expect(q(w, 'verification-row').attributes('data-state')).toBe('overdue')
    expect(buttons(w)).toEqual(['verification-force_stop'])
  })

  it('reads again at the moment the line would appear; 403 hides it and stops asking', async () => {
    const clock = fakeClock()
    try {
      const showAt = new Date(Date.now() + 10_000).toISOString()
      const read = apiFake.on(`GET ${PATH}`, answer(hidden({ run: runRaw({ show_at: showAt }) })), answer(raw()))
      const w = await mountRow()
      expect(q(w, 'verification-row').exists()).toBe(false)
      await clock.advance(9_000)
      expect(read.requests).toHaveLength(1)
      await clock.advance(2_000)
      await settle(2)
      expect(read.requests).toHaveLength(2)
      expect(q(w, 'verification-row').exists()).toBe(true)

      const denied = apiFake.on(`GET ${PATH}`, httpError(403, { ok: false, error: { code: 'flow_access_denied', message: 'no' } }))
      await clock.advance(VERIFICATION_SHOWN_POLL_MS)
      await settle(2)
      expect(q(w, 'verification-row').exists()).toBe(false)
      const reads = denied.requests.length
      await clock.advance(VERIFICATION_IDLE_POLL_MS * 2)
      expect(denied.requests.length).toBe(reads)
    } finally {
      clock.restore()
    }
  })

  it('stops reading once the line is gone', async () => {
    const clock = fakeClock()
    try {
      const read = apiFake.on(`GET ${PATH}`, answer(raw()))
      const w = await mountRow()
      w.unmount()
      wrappers.splice(wrappers.indexOf(w), 1)
      expect(read.requests.length).toBeGreaterThan(0)
      const reads = read.requests.length
      await clock.advance(VERIFICATION_IDLE_POLL_MS)
      await settle(2)
      expect(read.requests.length).toBe(reads)
    } finally {
      clock.restore()
    }
  })

  it('Japanese and English labels', async () => {
    apiFake.on(`GET ${PATH}`, answer(waiting()))
    const ja = await mountRow({}, 'graph', 'ja')
    expect(q(ja, 'verification-row').find('[data-test="inspector-slot-name"]').text()).toBe('検証')
    expect(badge(ja).text()).toBe('待機中')
    expect(q(ja, 'verification-cancel_waiting').text()).toBe('キャンセル')
    await q(ja, 'verification-cancel_waiting').trigger('click')
    expect(q(ja, 'verification-confirm').text()).toBe('確認')
    expect(q(ja, 'verification-dismiss').text()).toBe('戻る')
    unmountAll()
    apiFake.on(`GET ${PATH}`, answer(raw()))
    const en = await mountRow({}, 'graph', 'en')
    expect(badge(en).text()).toBe('Timed out')
    expect(q(en, 'verification-force_stop').text()).toBe('Force stop')
  })
})

describe('in the Inspector', () => {
  it('the line follows the Instruction · Report lines, before the memos', async () => {
    apiFake.on(`GET ${PATH}`, answer(raw()))
    const w = await mountRow()
    expect(sections(w)).toEqual(['taskCard', 'verification', 'cardMemo'])
    const names = w.findAll('[data-test="inspector-slot-name"]').map((n: { text: () => string }) => n.text())
    expect(names).toEqual(['지시서', '레포트', t(k('name'))])
  })

  it('the supplier stops reading when its scope ends or the registration no longer applies', async () => {
    const clock = fakeClock()
    try {
      const read = apiFake.on(`GET ${PATH}`, answer(hidden()))
      const target = ref(toInspectorTarget(selection()))
      const scope = effectScope()
      const visible = scope.run(() => useVerificationVisible(target))!
      await settle(2)
      expect(read.requests).toHaveLength(1)
      expect(visible.value).toBe(false)
      apiFake.on(`GET ${PATH}`, answer(raw()))
      await clock.advance(VERIFICATION_IDLE_POLL_MS)
      await settle(2)
      expect(visible.value).toBe(true)
      target.value = null
      await settle(2)
      expect(visible.value).toBe(false)
      const reads = read.requests.length
      await clock.advance(VERIFICATION_IDLE_POLL_MS * 2)
      expect(read.requests.length).toBe(reads)
      scope.stop()
    } finally {
      clock.restore()
    }
  })
})

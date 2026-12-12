// Shared server envelopes exercise the real API adapter, parser, reader and row.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'
import DesignerInspector from '@/features/designer/inspector/DesignerInspector.vue'
import verificationRegistration from '@/features/designer/inspector/features/verification/register'
import { createInspectorRegistry } from '@/features/designer/inspector/inspectorRegistry'
import InspectorSlotRow from '@/features/designer/inspector/parts/InspectorSlotRow.vue'
import type { FlowGraph, FlowGraphNode, FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { stopFailureContract } from '@testkit/seed/features/designer/inspector/features/verification/stopFailureContracts'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { resetVerificationAnswers } from '@/features/designer/inspector/features/verification/useVerification'

const FLOW = 'flow_verify_stop'
const PATH = `/api/v1/flows/${FLOW}/nodes/gn_4/self-check`

function selection(): FlowGraphSelection {
  const node: FlowGraphNode = {
    id: 'gn_4', kind: 'task', title: '알림 큐 분리', state: 'in_progress', docType: 'T', x: 0, y: 0,
    definition: { nodeType: 'document', docType: 'T', paletteItemId: 'doc_t', label: '알림 큐 분리', assignee: null, rootBound: false },
    document: null, slot: null,
    nodeRun: { status: 'running', openedAt: null, finishedAt: null, resultDocId: null, attemptId: 'att_1' },
  }
  const graph: FlowGraph = { flowId: FLOW, nodes: [node], edges: [], ownership: 'graph', draft: null, viewMode: 'revision' }
  return { projectId: 'flowgate', graph, node }
}
const SlotRows = defineComponent({ setup: () => () => h('div', [h(InspectorSlotRow, { name: '지시서', state: { label: '승인됨', tone: 'success' } })]) })
const fixture = createInspectorRegistry({
  './features/taskCard/register.ts': { default: { key: 'taskCard', order: 403, cardKinds: ['task'], requiresDocument: false, tab: { key: 'documents', component: SlotRows }, messages: { ko: {}, en: {}, ja: {} } } },
  './features/verification/register.ts': { default: verificationRegistration },
})

// Fallback routes must be registered before the scenario's exact verification response.
beforeEach(() => { answerReadsNotFound() })

async function mountRow() {
  const { wrapper } = await mountApp(DesignerInspector, { props: { selection: selection(), registry: fixture } })
  await settle(2)
  return wrapper
}
const q = (w: { find: (s: string) => any }, test: string) => w.find(`[data-test="${test}"]`)
const badge = (w: { find: (s: string) => any }) => w.find('[data-test="verification-row"] [data-test="inspector-slot-state"]')
const buttons = (w: { findAll: (s: string) => any[] }) => w.findAll('[data-test="verification-row"] button:not([data-test="inspector-slot-name"])').map((b) => b.attributes('data-test'))
/** The confirm dialog's own buttons: cancel, then confirm. */
const confirmDialog = (w: { findComponent: (c: unknown) => { findAll: (s: string) => any[] } }) => w.findComponent(ConfirmDialog)
async function pressConfirm() {
  const buttons = document.body.querySelectorAll<HTMLButtonElement>('.ui-confirm-actions button')
  expect(buttons).toHaveLength(2)
  buttons[1]!.click()
  await settle()
}

describe('server response -> HTTP adapter -> verification row', () => {
  afterEach(() => { resetVerificationAnswers() })

  it.each([
    ['host_changed', '서버가 바뀌어 확인할 수 없음'],
    ['processes_remain', '남은 프로세스가 있음'],
    ['owner_alive', '검증 작업이 아직 끝나지 않음'],
    ['ownership_unknown', '종료를 확인하지 못함'],
  ] as const)('renders the server reason %s and retries the same run', async (reason, message) => {
    const read = apiFake.on(`GET ${PATH}`, apiFake.ok(stopFailureContract[reason]))
    const w = await mountRow()
    expect(read.requests).toHaveLength(1)
    expect(q(w, 'verification-reason').text()).toBe(message)
    expect(buttons(w)).toEqual(['verification-retry_stop', 'verification-mark_ended'])
    const stop = apiFake.on(`POST ${PATH}/runs/scr_1/force-stop`, apiFake.ok(stopFailureContract.host_changed))
    await q(w, 'verification-retry_stop').trigger('click')
    await settle(2)
    expect(stop.requests).toHaveLength(1)
    expect(stop.requests[0]!.body).toEqual({})
    expect(q(w, 'verification-reason').text()).toBe('서버가 바뀌어 확인할 수 없음')
  })

  it.each(['retry_stop', 'mark_ended'] as const)('%s renders stopped then hides on the next read', async (button) => {
    const clock = fakeClock()
    try {
      const read = apiFake.on(`GET ${PATH}`, apiFake.ok(stopFailureContract.processes_remain), apiFake.ok(stopFailureContract.hidden))
      const action = button === 'mark_ended' ? 'mark-ended' : 'force-stop'
      const stop = apiFake.on(`POST ${PATH}/runs/scr_1/${action}`, apiFake.ok(stopFailureContract.stopped))
      const w = await mountRow()
      await q(w, 'verification-' + button).trigger('click')
      if (button === 'mark_ended') {
        expect(stop.requests).toHaveLength(0)
        await pressConfirm()
      }
      await settle(2)
      expect(stop.requests).toHaveLength(1)
      expect(badge(w).text()).toBe('종료됨')
      expect(q(w, 'verification-reason').exists()).toBe(false)
      expect(buttons(w)).toEqual([])
      await clock.advance(3000)
      await settle(2)
      expect(read.requests).toHaveLength(2)
      expect(q(w, 'verification-row').exists()).toBe(false)
    } finally {
      clock.restore()
    }
  })

  it.each(['selfcheck_mark_ended_not_applicable', 'selfcheck_state_conflict'])('refreshes on the server rejection %s', async (code) => {
    const read = apiFake.on(`GET ${PATH}`, apiFake.ok(stopFailureContract.processes_remain), apiFake.ok(stopFailureContract.host_changed))
    apiFake.on(`POST ${PATH}/runs/scr_1/mark-ended`, httpError(409, { ok: false, error: { code, message: code, params: {} } }))
    const w = await mountRow()
    await q(w, 'verification-mark_ended').trigger('click')
    await pressConfirm()
    await waitUntil(() => read.requests.length === 2)
    await settle(2)
    expect(read.requests).toHaveLength(2)
    expect(q(w, 'verification-reason').text()).toBe('서버가 바뀌어 확인할 수 없음')
    expect(confirmDialog(w).props('open')).toBe(false)
  })
})

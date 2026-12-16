// The work card's verification line: drawn only while the server says so, with its registration, the answer reader, the
// model of its buttons and times, and the [→] rule. The line's screen and timers are in verificationRowLine.spec.ts.
import { describe, expect, it } from 'vitest'
import VerificationRow from '@/features/designer/inspector/features/verification/VerificationRow.vue'
import verificationRegistration from '@/features/designer/inspector/features/verification/register'
import {
  VERIFICATION_IDLE_POLL_MS,
  VERIFICATION_SHOWN_POLL_MS,
  nextReadDelay,
  verificationRowView,
  verificationTimes,
  elapsedOf,
} from '@/features/designer/inspector/features/verification/verificationModel'
import { canGoTo, useVerificationVisible } from '@/features/designer/inspector/features/verification/useVerification'
import { inspectorRegistry } from '@/features/designer/inspector/inspectorRegistry'
import { toInspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { toCardVerification } from '@/features/document/api/cardVerification'
import type { FlowGraph, FlowGraphNode, FlowGraphNodeRun, FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'

const FLOW = 'flow_verify_row'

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
const v = (body: Record<string, unknown>) => toCardVerification(body)

describe('registration and answer', () => {
  it('a Graph work card line in the documents tab after the merge line', () => {
    const entry = inspectorRegistry.entries.find((item) => item.key === 'verification')!
    expect(entry).toBe(verificationRegistration)
    expect(entry.tab?.key).toBe('documents')
    expect(entry.tab?.component).toBe(VerificationRow)
    expect(entry.order).toBe(445)
    expect(entry.graphOnly).toBe(true)
    expect(entry.cardKinds).toEqual(['task'])
    expect(entry.ownerships).toEqual(['graph'])
    expect(entry.tab?.visible).toBe(useVerificationVisible)
    expect(entry.requiresDocument).toBe(false)
  })

  it('reads the answer; an unknown state or visible:false is hidden, unknown actions are dropped', () => {
    const shown = v(raw({ actions: ['force_stop', 'explode'] }))
    expect(shown).toMatchObject({ flowId: FLOW, nodeKey: 'gn_4', visible: true, state: 'overdue', actions: ['force_stop'] })
    expect(shown.run).toMatchObject({ runId: 'scr_1', status: 'running', elapsedSeconds: 300, showAt: '2026-11-19T08:46:00Z' })
    expect(v(raw({ state: 'weird' }))).toMatchObject({ visible: false, state: 'hidden' })
    expect(v(raw({ visible: false }))).toMatchObject({ visible: false, state: 'hidden' })
    expect(v(waiting()).blocker).toMatchObject({ runId: 'scr_h', flowId: FLOW, nodeKey: 'gn_2', label: '3. 알림 큐 분리', projectId: 'flowgate' })
    expect(v(waiting({ label: null })).blocker?.label).toBe('gn_2')
    expect(toCardVerification(null, FLOW, 'gn_4')).toMatchObject({ flowId: FLOW, nodeKey: 'gn_4', state: 'hidden', run: null })
  })

  it('the model: line, buttons, next read, tooltip times', () => {
    expect(verificationRowView(v(hidden()), true)).toBeNull()
    expect(verificationRowView(v(raw()), true)).toEqual({ state: 'overdue', tone: 'danger', danger: true, focus: false, buttons: ['force_stop'], reason: null })
    expect(verificationRowView(v(raw({ state: 'stop_failed' })), true)?.buttons).toEqual(['retry_stop'])
    expect(verificationRowView(v(waiting()), true)).toMatchObject({ tone: 'warning', focus: true, buttons: ['go', 'cancel_waiting'] })
    expect(verificationRowView(v(waiting()), false)?.buttons).toEqual(['cancel_waiting'])
    expect(verificationRowView(v(raw({ state: 'stopped', actions: [] })), true)).toMatchObject({ tone: 'success', buttons: [] })
    expect(verificationRowView(v(raw({ state: 'cancelled', actions: [] })), true)).toMatchObject({ tone: 'hold', buttons: [] })

    const now = Date.parse('2026-11-19T08:45:00Z')
    expect(nextReadDelay(v(raw()), now)).toBe(VERIFICATION_SHOWN_POLL_MS)
    expect(nextReadDelay(v(hidden()), now)).toBe(VERIFICATION_IDLE_POLL_MS)
    expect(nextReadDelay(v(hidden({ run: runRaw({ show_at: '2026-11-19T08:45:10Z' }) })), now)).toBe(10500)
    expect(nextReadDelay(v(hidden({ run: runRaw({ show_at: '2026-11-19T09:45:00Z' }) })), now)).toBe(VERIFICATION_IDLE_POLL_MS)
    expect(nextReadDelay(v(hidden({ run: runRaw({ show_at: '2026-11-19T08:40:00Z' }) })), now)).toBe(VERIFICATION_SHOWN_POLL_MS)
    expect(nextReadDelay(null, now)).toBe(VERIFICATION_IDLE_POLL_MS)

    expect(elapsedOf(300)).toBe('5:00')
    expect(elapsedOf(3725)).toBe('62:05')
    expect(elapsedOf(null)).toBeNull()
    expect(verificationTimes(v(raw()))).toMatch(/^\d{2}:\d{2} · 5:00$/)
    expect(verificationTimes(v(raw({ state: 'stopped', run: runRaw({ finished_at: '2026-11-19T08:48:00Z' }) })))).toMatch(/^\d{2}:\d{2}$/)
    expect(verificationTimes(v(waiting()))).toMatch(/· 5:00$/)
  })

  it('[→] only to a card of the same Flow or the open project', () => {
    const target = toInspectorTarget(selection())!
    expect(canGoTo(target, v(waiting()))).toBe(true)
    expect(canGoTo(target, v(waiting({ flow_id: 'flow_verify_other' })))).toBe(true)
    expect(canGoTo(target, v(waiting({ flow_id: 'other.flow', project_id: 'other' })))).toBe(false)
    expect(canGoTo(target, v(raw()))).toBe(false)
  })
})

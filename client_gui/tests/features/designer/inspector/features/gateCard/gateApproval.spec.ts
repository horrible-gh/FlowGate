import { describe, expect, it } from 'vitest'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import GateActions from '@/features/designer/inspector/features/gateCard/GateActions.vue'
import { gateHeaderState } from '@/features/designer/inspector/features/gateCard/gateHeaderModel'
import { approveGateTarget, gateApprovalView } from '@/features/designer/inspector/features/gateCard/useGateApproval'
import { gateContextOf } from '@/features/designer/inspector/features/gateCard/useGateContext'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden, httpError } from '@testkit/network/httpErrors'
import {
  DECISION_ROUTE,
  gateReceipt,
  gateRun,
  gateServer,
  mountGate,
  RUN_READ_ROUTE,
  SETTINGS_READ_ROUTE,
  SETTINGS_WRITE_ROUTE,
} from '@testkit/seed/features/designer/inspector/features/gateCard/gateServer'
import { settle } from '@testkit/time/settle'

const HELD = { can_decide: false, decision_in_progress: true }

describe('the approval a card and the Inspector header share', () => {
  it('acquires an unselected gate, reloads its version and attempt, and suppresses rapid duplicate presses', async () => {
    const server = gateServer()
    const slow = apiFake.hold()
    apiFake.on(SETTINGS_READ_ROUTE, slow.reply, server.answerSettings)
    apiFake.on(DECISION_ROUTE, server.decided(() => gateRun(server.ids, 'open', 'idle', { decision_in_progress: true, recovery: { status: 'accepted' } })))
    const first = approveGateTarget(server.target)
    expect(await approveGateTarget(server.target)).toBe(false)
    await settle()
    expect(server.requests.decisions()).toEqual([])

    server.settings.settings_version = 17
    slow.release(apiFake.ok(structuredClone(server.settings)))
    expect(await first).toBe(true)
    expect(server.requests.decisions()).toHaveLength(1)
    expect(server.requests.decisions()[0]!.body).toMatchObject({ decision: 'confirm', expected_attempt_id: server.ids.attemptId, expected_settings_version: 17 })
    const { gate, ...node } = server.node()
    expect(gateHeaderState(gate, node).key).toBe('publishing')
    expect(await approveGateTarget(server.target)).toBe(false)
    expect(server.requests.decisions()).toHaveLength(1)
  })

  it('shares the in-flight request with the Inspector header and never changes the selection on the card press', async () => {
    const server = gateServer()
    const answer = apiFake.hold()
    apiFake.on(DECISION_ROUTE, answer.reply)
    const actions = await mountGate(server, GateActions)
    const { gate, ...node } = server.node()
    const data = { kind: 'approval', title: 'Gate', selected: false, state: null, gateState: gateHeaderState(gate, node), approvable: true }
    const card = await mountApp(FlowNodeCard, {
      props: { id: server.ids.nodeKey, data, onApprove: () => { void approveGateTarget(server.target) } },
      stubs: { Handle: true },
    })
    let clicks = 0
    card.wrapper.element.addEventListener('click', () => { clicks += 1 })
    const approve = card.wrapper.get('[data-test="designer-canvas-node-approve"]')
    await approve.trigger('pointerdown')
    await approve.trigger('click')
    await settle(2)
    await actions.get('[data-test="gate-confirm"]').trigger('click')
    await settle()
    expect(server.requests.decisions()).toHaveLength(1)
    expect(card.wrapper.emitted('approve')).toEqual([[server.ids.nodeKey]])
    expect(clicks).toBe(0)
    expect(approve.classes()).toContain('nodrag')
    answer.release(apiFake.ok({ run: server.setGate('open', 'idle', { ...HELD, recovery: { status: 'accepted' } }) }))
    await settle(2)
  })

  it('blocks the approval after a refused setting until that field is saved successfully', async () => {
    const server = gateServer()
    const actions = await mountGate(server, GateActions)
    const context = gateContextOf(server.target)!
    apiFake.on(SETTINGS_WRITE_ROUTE, httpError(409, { ok: false, error: { code: 'gate_context_changed' } }), server.answerWrite)
    await context.change('auto_approve', true)
    await settle(2)
    expect(actions.get('[data-test="gate-confirm"]').attributes('disabled')).toBeDefined()
    expect(await approveGateTarget(server.target)).toBe(false)
    expect(server.requests.decisions()).toEqual([])
    await context.retry('auto_approve')
    await settle(2)
    expect(actions.get('[data-test="gate-confirm"]').attributes('disabled')).toBeUndefined()
  })

  it.each([
    [{ phase_note: 'gate_conflict' }, { status: 'failed' }, 'reason.conflict'],
    [{ status: 'pending' }, { status: 'accepted' }, 'reason.decision_in_progress'],
  ])('explains the latest held approval %j after the first card click', async (job, recovery, reason) => {
    const server = gateServer()
    server.setGate('open', 'idle', { ...HELD, job, recovery })
    expect(await approveGateTarget(server.target)).toBe(false)
    await settle()
    expect(server.requests.decisions()).toEqual([])
    expect(gateApprovalView(server.target.flowId, server.target.nodeId, server.ids.attemptId)).toMatchObject({
      blocked: true,
      reason: `gui.inspector.gateCard.${reason}`,
    })
  })

  it('leaves a failed initial card read retryable and explains its cause', async () => {
    const server = gateServer()
    apiFake.on(SETTINGS_READ_ROUTE, forbidden(), server.answerSettings)
    expect(await approveGateTarget(server.target)).toBe(false)
    const view = gateApprovalView(server.target.flowId, server.target.nodeId, server.ids.attemptId)
    expect(view.blocked).toBe(false)
    expect(view.reason).toBe('gui.inspector.gateCard.failure.forbidden')
    expect(server.requests.decisions()).toEqual([])
    expect(await approveGateTarget(server.target)).toBe(true)
    expect(server.requests.decisions()).toHaveLength(1)
  })

  it('does not reuse one flow context for a gate with the same node key in another flow', async () => {
    const server = gateServer()
    const first = server.target
    const other = { ...first, flowId: `${first.flowId}_other` }
    const firstRead = `/api/v1/flows/${first.flowId}/runs/current`
    apiFake.on(RUN_READ_ROUTE, (request) => apiFake.ok({ run: request.path === firstRead ? server.run : { ...server.run, run_id: 'other_run' } }))
    apiFake.on(DECISION_ROUTE, (request) => apiFake.ok({
      run: { ...gateRun(server.ids, 'done', 'idle', { decision: gateReceipt(server.ids.attemptId) }), run_id: request.path.split('/')[4] },
    }))
    expect(await approveGateTarget(first)).toBe(true)
    expect(await approveGateTarget(other)).toBe(true)
    expect(server.requests.decisions().map((request) => request.path)).toEqual([
      `/api/v1/runs/${server.ids.runId}/nodes/${server.ids.nodeKey}/gate-decision`,
      `/api/v1/runs/other_run/nodes/${server.ids.nodeKey}/gate-decision`,
    ])
  })
})

import { describe, expect, it } from 'vitest'
import { cancelGateTarget } from '@/features/designer/inspector/features/gateCard/useGateApproval'
import { gateContextOf } from '@/features/designer/inspector/features/gateCard/useGateContext'
import {
  dialogButton,
  dialogOpen,
  dialogTitle,
  gateServer,
  GateView,
  mountGate,
  type GateServer,
} from '@testkit/seed/features/designer/inspector/features/gateCard/gateServer'
import { settle } from '@testkit/time/settle'

const cancelPath = (server: GateServer) => `/api/v1/runs/${server.ids.runId}/nodes/${server.ids.nodeKey}/gate-cancel`

describe('cancelling a gate from the Inspector and from a card', () => {
  it.each([null, 'revision'] as const)('cancels after confirmation with readOnly=%s and shows the canceled receipt', async (readOnly) => {
    const server = gateServer()
    server.setGate('open', 'idle', { can_cancel: true })
    const wrapper = await mountGate(server, GateView, { target: { ...server.target, readOnly } })

    await wrapper.get('[data-test="gate-cancel"]').trigger('click')
    await settle()
    expect(dialogOpen()).toBe(true)
    expect(dialogTitle()).toBe('확인 카드 실행을 취소할까요?')
    expect(server.requests.cancels()).toEqual([])

    await dialogButton('계속 대기').trigger('click')
    await settle()
    expect(dialogOpen()).toBe(false)
    expect(server.requests.cancels()).toEqual([])

    await wrapper.get('[data-test="gate-cancel"]').trigger('click')
    await dialogButton('취소').trigger('click')
    await settle(2)
    expect(server.requests.cancels().map((request) => request.path)).toEqual([cancelPath(server)])
    expect(wrapper.find('[data-test="gate-cancel"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="gate-result-value"]').text()).toBe('취소됨')
  })

  it.each(['archived', 'conflict'] as const)('blocks Inspector and card cancellation for %s', async (readOnly) => {
    const server = gateServer()
    server.setGate('open', 'idle', { can_cancel: true })
    const target = { ...server.target, readOnly }
    const wrapper = await mountGate(server, GateView, { target })
    expect(wrapper.get('[data-test="gate-cancel"]').attributes('disabled')).toBeDefined()
    expect(await cancelGateTarget(target, server.ids.attemptId)).toBe(false)
    await settle()
    expect(server.requests.cancels()).toEqual([])
  })

  it('cancels a revision view card gate using the fresh attempt and settings version', async () => {
    const server = gateServer()
    server.setGate('open', 'idle', { can_cancel: true })
    server.settings.settings_version = 17
    const target = { ...server.target, readOnly: 'revision' as const }
    expect(await cancelGateTarget(target, server.ids.attemptId)).toBe(true)
    const cancels = server.requests.cancels()
    expect(cancels.map((request) => request.path)).toEqual([cancelPath(server)])
    expect(cancels[0]!.body).toEqual({ request_id: expect.any(String), expected_attempt_id: server.ids.attemptId, expected_settings_version: 17 })
  })

  it.each(['stale-attempt', 'forbidden', 'decision-held'])('refuses card cancellation after the reload: %s', async (reason) => {
    const server = gateServer()
    server.setGate('open', 'idle', { can_cancel: reason !== 'forbidden', decision_in_progress: reason === 'decision-held' })
    const target = { ...server.target, readOnly: 'revision' as const }
    expect(await cancelGateTarget(target, reason === 'stale-attempt' ? 'old-attempt' : server.ids.attemptId)).toBe(false)
    await settle()
    // The refusal is judged on what the server just said, so the gate was read before it.
    expect(server.requests.runs()).toHaveLength(1)
    expect(server.requests.cancels()).toEqual([])
  })

  it('hides the pre-decision cancel while an approval is held', async () => {
    const server = gateServer()
    server.setGate('open', 'idle', { decision_in_progress: true, can_decide: false, can_cancel: false })
    const wrapper = await mountGate(server)
    expect(wrapper.get('[data-test="gate-result-value"]').text()).toBe('반영 중')
    expect(wrapper.find('[data-test="gate-cancel"]').exists()).toBe(false)
  })

  it('shows a held approval as publishing without a Time Machine hint', async () => {
    const server = gateServer()
    server.setGate('open', 'idle', { decision_in_progress: true, can_decide: false, can_cancel: false })
    const wrapper = await mountGate(server)
    expect(wrapper.get('[data-test="gate-result-value"]').text()).toBe('반영 중')
    expect(wrapper.text()).not.toContain('Time Machine')
  })

  it('dismisses a cancel confirmation when the attempt changes', async () => {
    const server = gateServer()
    server.setGate('open', 'idle', { can_cancel: true })
    const wrapper = await mountGate(server)
    await wrapper.get('[data-test="gate-cancel"]').trigger('click')
    await settle()
    expect(dialogOpen()).toBe(true)
    server.setAttempt('new-attempt')
    await gateContextOf(server.target)!.reload()
    await settle()
    // The dialog is gone, so its confirm button cannot be pressed for the old attempt any more.
    expect(dialogOpen()).toBe(false)
    expect(server.requests.cancels()).toEqual([])
  })
})

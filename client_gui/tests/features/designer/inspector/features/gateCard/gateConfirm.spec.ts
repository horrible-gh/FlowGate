import { describe, expect, it } from 'vitest'
import GateActions from '@/features/designer/inspector/features/gateCard/GateActions.vue'
import GateHeader from '@/features/designer/inspector/features/gateCard/GateHeader.vue'
import { gateFailureKey } from '@/features/designer/inspector/features/gateCard/gateCardModel'
import gateMessages from '@/features/designer/inspector/features/gateCard/messages'
import registration from '@/features/designer/inspector/features/gateCard/register'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import i18n from '@shared/i18n'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import {
  DECISION_ROUTE,
  gateReceipt,
  gateRun,
  gateServer,
  mountGate,
} from '@testkit/seed/features/designer/inspector/features/gateCard/gateServer'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

describe('confirming a gate from the Inspector', () => {
  it.each(['running', 'idle'])('enables the approval of an open gate in a %s run and registers the header parts', async (runStatus) => {
    const server = gateServer()
    server.setGate('open', runStatus)
    const wrapper = await mountGate(server)
    expect(wrapper.get('[data-test="gate-result"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="gate-result-value"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="gate-confirm"]').attributes('disabled')).toBeUndefined()
    expect(registration.headerAction).toBe(GateActions)
    expect(registration.headerState).toBe(GateHeader)
    expect(registration.headerStateApplies?.(server.target)).toBe(true)
  })

  it('shows publishing and no archive chip while the intent is accepted, and takes completion from the server read', async () => {
    const clock = fakeClock()
    const server = gateServer()
    const answer = apiFake.hold()
    apiFake.on(DECISION_ROUTE, answer.reply)
    const wrapper = await mountGate(server)
    await wrapper.get('[data-test="gate-confirm"]').trigger('click')
    await wrapper.get('[data-test="gate-confirm"]').trigger('click')
    await settle()
    expect(server.requests.decisions()).toHaveLength(1)
    expect(server.requests.decisions()[0]!.body).toMatchObject({ decision: 'confirm', expected_attempt_id: server.ids.attemptId, expected_settings_version: 3 })
    expect(wrapper.get('[data-test="gate-confirm"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-test="gate-archived"]').exists()).toBe(false)

    const inProgress = server.setGate('open', 'idle', {
      decision_in_progress: true,
      settings_locked: true,
      decision: { ...gateReceipt(server.ids.attemptId), result: 'in_progress', status: 'accepted' },
    })
    answer.release(apiFake.ok({ run: inProgress }))
    await settle(2)
    expect(wrapper.get('[data-test="gate-result-value"]').text()).toBe('반영 중')
    expect(wrapper.get('[data-test="gate-confirm"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-test="gate-archived"]').exists()).toBe(false)

    server.setGate('done', 'idle', { archived: true, settings_locked: true, decision: gateReceipt(server.ids.attemptId) })
    server.events.emit('gate_publish_job_changed', { groupId: server.target.flowId })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle(2)
    expect(wrapper.get('[data-test="gate-result-description"]').text()).toBe('reviewed')
    expect(wrapper.find('[data-test="gate-result-value"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="gate-archived"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="gate-confirm"]').exists()).toBe(false)
  })

  it.each([
    ['pending', 'idle', {}],
    ['pending', 'idle', { recovery_reset_required: true }],
    ['open', 'paused', {}],
    ['open', 'stopping', {}],
  ])('keeps the approval off for a %s gate in an %s run (%j) without a decision request', async (status, runStatus, flags) => {
    const server = gateServer()
    server.setGate(status, runStatus, { can_decide: false, ...flags })
    const wrapper = await mountGate(server)
    const confirm = wrapper.get('[data-test="gate-confirm"]')
    if ('recovery_reset_required' in flags) expect(wrapper.get('[data-test="gate-result-value"]').text()).toBe('복구 필요')
    else expect(wrapper.find('[data-test="gate-result-value"]').exists()).toBe(false)
    expect(confirm.attributes('disabled')).toBeDefined()
    await confirm.trigger('click')
    await settle()
    expect(server.requests.decisions()).toEqual([])
  })

  it.each([
    ['gate_settings_invalid', '설정 탭에서 반영 설정을 확인해 주세요'],
    ['gate_git_unavailable', '사용 가능한 Git 작업 슬롯이 없어 확인하지 못했습니다'],
    ['gate_context_changed', '설정 또는 확인 회차가 변경되었습니다. 최신 값을 확인한 뒤 다시 시도해 주세요'],
    ['gate_decision_in_progress', '다른 확인 요청을 처리 중입니다. 처리가 끝난 뒤 다시 시도해 주세요'],
    ['gate_request_conflict', '같은 요청 ID의 내용이 달라 확인하지 못했습니다. 최신 상태를 확인한 뒤 다시 시도해 주세요'],
  ] as const)('explains %s through the failure tooltip in ko, en and ja', async (code, message) => {
    expect(gateFailureKey({ kind: 'other', status: 409, code })).toBe(`failure.${code}`)
    const server = gateServer()
    apiFake.on(DECISION_ROUTE, httpError(409, { ok: false, error: { code } }))
    const wrapper = await mountGate(server)
    await wrapper.get('[data-test="gate-confirm"]').trigger('click')
    await settle(2)
    expect(wrapper.get('[data-test="inspector-gate-actions"]').classes()).toContain('is-failed')
    expect(wrapper.get('[data-test="gate-confirm"]').attributes('title')).toBe(message)
    for (const locale of ['ko', 'en', 'ja'] as const) {
      i18n.global.locale.value = locale
      await settle()
      expect(gateMessages[locale].failure[code]).toBeTruthy()
      expect(wrapper.get('[data-test="gate-confirm"]').attributes('title')).toBe(gateMessages[locale].failure[code])
    }
  })

  it('reads the gate again before it sends the identical request again after a lost response', async () => {
    const clock = fakeClock()
    const server = gateServer()
    apiFake.on(DECISION_ROUTE, networkError(), server.decided(() => gateRun(server.ids, 'done', 'idle', { decision: gateReceipt(server.ids.attemptId, false) })))
    const wrapper = await mountGate(server)
    const before = apiFake.requests.length
    await wrapper.get('[data-test="gate-confirm"]').trigger('click')
    await settle()
    // The lost response left the connection check running; its answer lets the waiting reads and the second send go out.
    await restoreConnection(clock)
    await settle(2)
    // After the answer the gate is read once more, so only the first three calls tell the order.
    const calls = apiFake.requests.slice(before).filter((request) => /runs\/current$|gate-decision$/.test(request.path)).slice(0, 3)
    expect(calls.map((request) => `${request.method} ${request.path.split('/').pop()}`)).toEqual(['POST gate-decision', 'GET current', 'POST gate-decision'])
    expect(calls[2]!.body).toEqual(calls[0]!.body)
    expect(wrapper.find('[data-test="gate-result-value"]').exists()).toBe(false)
  })
})

import { describe, expect, it } from 'vitest'
import { gateContextOf } from '@/features/designer/inspector/features/gateCard/useGateContext'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { gateServer, mountGate } from '@testkit/seed/features/designer/inspector/features/gateCard/gateServer'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

describe('a gate that follows the server events', () => {
  it('reads the run and the settings again on re-entry, on a run event and on a reconnect', async () => {
    const clock = fakeClock()
    const server = gateServer()
    const wrapper = await mountGate(server)
    const reads = server.requests.runs().length
    const passWindow = async () => {
      await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
      await settle(2)
    }

    server.events.emit('graph_node_state_changed', { groupId: server.target.flowId })
    await passWindow()
    expect(server.requests.runs()).toHaveLength(reads + 1)
    expect(server.requests.settingsReads()).toHaveLength(reads + 1)

    server.events.reconnect()
    await passWindow()
    expect(server.requests.runs()).toHaveLength(reads + 2)
    expect(server.requests.settingsReads()).toHaveLength(reads + 2)

    wrapper.unmount()
    await mountGate(server)
    expect(server.requests.runs()).toHaveLength(reads + 3)
    expect(server.requests.settingsReads()).toHaveLength(reads + 3)
  })

  it.each(['git_pending_changed', 'git_finalize_done'])('refreshes an open Inspector on %s without another approval', async (event) => {
    const clock = fakeClock()
    const server = gateServer()
    server.setGate('open', 'idle', { can_decide: false, decision_in_progress: true, job: { phase_note: 'gate_conflict' }, recovery: { status: 'failed', retryable: false } })
    const wrapper = await mountGate(server)
    const context = gateContextOf(server.target)!
    expect(wrapper.get('[data-test="gate-result-value"]').text()).toBe('충돌 검수 대기')
    expect(wrapper.find('[data-test="gate-conflict-line"]').exists()).toBe(true)
    expect(context.gate.value?.recovery?.retryable).toBe(false)

    server.setGate('open', 'idle', { can_decide: false, decision_in_progress: true, job: { status: 'pending' }, recovery: { status: 'accepted', retryable: false } })
    server.events.emit(event, { groupId: server.target.flowId })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle(2)
    expect(context.gate.value?.recovery?.status).toBe('accepted')
    expect(wrapper.get('[data-test="gate-result-value"]').text()).toBe('반영 중')
    expect(wrapper.find('[data-test="gate-conflict-line"]').exists()).toBe(false)
    expect(server.requests.decisions()).toEqual([])
  })
})

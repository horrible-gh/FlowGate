import { describe, expect, it } from 'vitest'
import { approveGateTarget } from '@/features/designer/inspector/features/gateCard/useGateApproval'
import { gateServer, mountGateFrame } from '@testkit/seed/features/designer/inspector/features/gateCard/gateServer'

describe('the gate in the whole Inspector frame', () => {
  it('keeps the header kind, title, memo, status and more beside the decision bar, with the result box on the documents tab', async () => {
    const server = gateServer()
    const wrapper = await mountGateFrame(server)
    const header = wrapper.get('[data-test="designer-inspector-header"]')
    for (const test of ['gate-confirm', 'designer-inspector-kind', 'designer-inspector-memo', 'designer-inspector-title', 'designer-inspector-more']) {
      expect(header.find(`[data-test="${test}"]`).exists()).toBe(true)
    }
    expect(header.text()).not.toContain('시안 상태 초기화')
    expect(wrapper.findAll('[data-test="designer-inspector-tabs"] [role="tab"]').map((tab) => tab.text())).toEqual(['문서', '설정', 'Q&A'])
    expect(wrapper.findAll('[data-test="designer-inspector-section"]').map((section) => section.attributes('data-key'))).toEqual(['gateCard', 'cardMemo'])
    expect(wrapper.get('[data-test="gate-result"]').text()).toContain('확인 결과')
  })

  it('reads an accepted decision of another tab or after a reload without sending another approval', async () => {
    const server = gateServer()
    server.setGate('open', 'idle', { can_decide: false, decision_in_progress: true, recovery: { status: 'accepted' } })
    expect(await approveGateTarget(server.target)).toBe(false)
    expect(server.requests.decisions()).toEqual([])

    const wrapper = await mountGateFrame(server)
    expect(wrapper.get('[data-test="gate-header-state"]').attributes('data-state')).toBe('publishing')
    expect(wrapper.find('[data-test="designer-inspector-pill"]').exists()).toBe(false)
    expect(server.requests.decisions()).toEqual([])
  })
})

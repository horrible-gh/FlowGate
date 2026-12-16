import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { waitForRoute } from '@testkit/seed/features/settings/settingsAccessFixtures'
import { expectAgentFamilyOnly, rec, serveAgents, type AgentsServer } from '@testkit/seed/features/settings/views/agentsServer'
import { ADMIN, beginSession, calls, endSession, forgetWrapper, open, router, writes } from '@testkit/seed/features/settings/views/systemSession'
import { setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { waitUntil } from '@testkit/time/waitUntil'

let server: AgentsServer

beforeEach(async () => {
  await beginSession()
  server = serveAgents()
})
afterEach(() => {
  endSession()
  expectAgentFamilyOnly()
})

describe('overview needs-attention list', () => {
  it('the administrator overview reads the list once and lists what needs a look; the check button opens that agent', async () => {
    const w = await open('/settings')
    expect(calls()).toEqual(['GET /api/v1/system/agents'])
    const items = w.findAll('[data-attention]')
    expect(items.map((i) => i.attributes('data-attention'))).toEqual(['agt_b_offline', 'agt_c_incompat', 'agt_d_revoked'])
    expect(items[0].text()).toContain('build-offline 오프라인')
    expect(items[1].text()).toContain('build-incompatible 프로토콜 비호환')
    await items[0].get('[data-testid="hub-attention-go"]').trigger('click')
    await waitForRoute('/settings/system/agents')
    await waitUntil(() => w.find('[data-testid="agent-detail"]').exists())
    expect(w.get('[data-testid="agent-detail"]').attributes('data-agent')).toBe('agt_b_offline')
    expect(router.currentRoute.value.query).toEqual({})
    expect(writes()).toEqual([])
  })

  it('nothing to look at: the empty notice; a non-administrator overview sends nothing and shows no needs-attention list', async () => {
    server.agents = [rec('agt_f_local', 'local-runner', { location: 'local', connection_mode: null })]
    let w = await open('/settings')
    expect(w.get('[data-testid="hub-attention-empty"]').text()).toContain('확인이 필요한 항목이 없습니다')
    w.unmount()
    forgetWrapper()
    const before = calls().length
    setCurrentUserWithCaps({ ...ADMIN, isAdmin: false })
    w = await open('/settings')
    expect(w.find('[data-testid="hub-attention"]').exists()).toBe(false)
    expect(calls().slice(before)).toEqual([])
  })
})

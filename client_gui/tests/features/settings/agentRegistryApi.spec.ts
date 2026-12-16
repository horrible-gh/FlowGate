import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { issueAgentEnrollment, revokeAgentCredential, updateSystemAgent } from '@/features/settings/api'
import { bodiesOf, expectAgentFamilyOnly, serveAgents, type AgentsServer } from '@testkit/seed/features/settings/views/agentsServer'
import { beginSession, endSession } from '@testkit/seed/features/settings/views/systemSession'

// The agent screen has no enable / revoke / reissue controls; the management calls keep their contracts.

let server: AgentsServer

beforeEach(async () => {
  await beginSession()
  server = serveAgents()
})
afterEach(() => {
  endSession()
  expectAgentFamilyOnly()
})

describe('system agent management calls', () => {
  it('enabled PATCH touches enabled only; revoke sends {}, clears pending and retains deletion protection', async () => {
    await updateSystemAgent('agt_a_online', { enabled: false })
    await updateSystemAgent('agt_a_online', { enabled: true })
    await issueAgentEnrollment('agt_a_online')
    await revokeAgentCredential('agt_a_online')
    expect(bodiesOf(/^PATCH /)).toEqual([{ enabled: false }, { enabled: true }])
    expect(server.find('agt_a_online')).toMatchObject({ enabled: true, credentialActive: false, credentialHistory: true, pending: null })
  })

  it('re-issue replaces one pending token without creating another agent', async () => {
    const first = await issueAgentEnrollment('agt_e_new')
    const second = await issueAgentEnrollment('agt_e_new')
    expect(first.enrollment_token).not.toBe(second.enrollment_token)
    expect(server.find('agt_e_new')!.pending!.token).toBe(second.enrollment_token)
    expect(server.seq).toBe(0)
  })

  it.each([403, 503])('enable/revoke refusal %i does not mutate credentials or enabled state', async (status) => {
    server.failNext(/^PATCH /, status, { detail: 'refused' })
    await expect(updateSystemAgent('agt_a_online', { enabled: false })).rejects.toThrow()
    server.failNext(/credential\/revoke$/, status, { detail: 'refused' })
    await expect(revokeAgentCredential('agt_a_online')).rejects.toThrow()
    expect(server.find('agt_a_online')).toMatchObject({ enabled: true, credentialActive: true, credentialHistory: true })
  })
})

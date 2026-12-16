import { describe, expect, it } from 'vitest'
import { httpError } from '@testkit/network/httpErrors'
import { mountAiTab, openAiGear } from '@testkit/seed/features/designer/inspector/features/settings/aiTabServer'
import { settle } from '@testkit/time/settle'

const SETTINGS_PATH = '/api/v1/flows/f/nodes/gn_1/settings'
const NO_CONTEXT = { run_id: null, graph_revision_no: null, draft_version: null }

describe('SettingsTab AI writes', () => {
  it('writes one role with the confirmed version and leaves the other roles, the legacy values, the count and the basis alone', async () => {
    const { wrapper, server } = await mountAiTab()
    const fields = structuredClone(server.raw.fields)
    const otherRoles = structuredClone(server.raw.ai_roles!.roles)
    await wrapper.get('[data-role="instruction"] select').setValue('assigned:a')
    await settle(2)
    expect(server.writes()).toHaveLength(1)
    expect(server.writes()[0]).toMatchObject({ method: 'PATCH', path: SETTINGS_PATH })
    expect(server.written()[0]).toEqual({
      field: 'instruction_role',
      value: { kind: 'assigned', provider_id: 'a' },
      expected_settings_version: 7,
      expected_context: NO_CONTEXT,
    })
    expect(server.raw.fields).toEqual(fields)
    expect(server.raw.ai_roles!.roles.execution).toEqual(otherRoles.execution)
    expect(server.raw.ai_roles!.roles.review).toEqual(otherRoles.review)
    await openAiGear(wrapper, 'execution')
    await wrapper.get('[data-test="inspector-run-settings-restart"]').setValue('1')
    await settle(2)
    expect(server.written()[1]).toEqual({ field: 'restart', value: 1, expected_settings_version: 8, expected_context: NO_CONTEXT })
  })

  it('shows a refused role write as a failure icon and reads the card again instead of keeping the picked AI', async () => {
    const { wrapper, server } = await mountAiTab()
    server.refuseWrites(httpError(409, { error: { code: 'card_roles_unavailable' } }))
    await wrapper.get('[data-role="instruction"] select').setValue('assigned:a')
    await settle(2)
    expect(server.writes()).toHaveLength(1)
    expect(wrapper.get('[data-test="inspector-failure-icon"]').attributes('title')).toContain('카드 AI 역할 설정을 사용할 수 없습니다')
    expect((wrapper.get('[data-role="instruction"] select').element as HTMLSelectElement).value).toBe('')
    expect(server.reads()).toHaveLength(2)
  })
})

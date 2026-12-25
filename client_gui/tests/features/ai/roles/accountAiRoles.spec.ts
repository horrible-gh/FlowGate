import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { mountApp } from '@testkit/mount/mountApp'
import { accountRaw, notUsed } from '@testkit/seed/features/ai/roleReplies'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { applyFirstAiRoleSetup, getMyAiRoles, putMyAiRoles } from '@/features/ai/api'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import AiRoleSelect from '@/features/ai/roles/AiRoleSelect.vue'
import AiRoleDefaultsSection from '@/features/ai/roles/AiRoleDefaultsSection.vue'

registerAppMessages(i18n)

const ROLES_PATH = '/api/v1/me/ai-roles'

describe('the account AI roles API and shared controls', () => {
  beforeEach(() => {
    setCurrentUserWithCaps({ username: 'one', email: null, isAdmin: false })
    serveSeededUserRefresh()
    i18n.global.locale.value = 'ko'
  })
  afterEach(() => setCurrentUserWithCaps(null))

  it('maps unset, count and None without using default-provider APIs', async () => {
    apiFake.on(`GET ${ROLES_PATH}`, apiFake.ok(accountRaw()))
    const answer = await getMyAiRoles()
    await settle()
    expect(apiFake.sequence().filter(request => request !== 'GET /api/v1/me/capabilities')).toEqual([`GET ${ROLES_PATH}`])
    expect(answer).toMatchObject({ setupCompleted: false, selectableCount: 1, roles: { instruction: { state: 'unset', value: null } }, options: [{ id: 'a', name: 'None' }] })
  })

  it('writes three object values together and accepts all not_used', async () => {
    const put = apiFake.on(`PUT ${ROLES_PATH}`, apiFake.ok(accountRaw(true)))
    expect((await putMyAiRoles(notUsed)).setupCompleted).toBe(true)
    await putMyAiRoles({ ...notUsed, execution: { kind: 'assigned', providerId: 'a' } })
    await settle()
    expect(put.requests[0].body).toEqual({ roles: { instruction: { kind: 'not_used' }, execution: { kind: 'not_used' }, review: { kind: 'not_used' } } })
    expect((put.requests[1].body as { roles: Record<string, unknown> }).roles.execution).toEqual({ kind: 'assigned', provider_id: 'a' })
  })

  it('first setup: one POST to the Flow with the request id and three values; its answer carries the account', async () => {
    apiFake.on('POST /api/v1/flows/:id/ai-roles/first-setup', apiFake.ok({
      flow_id: 'f', request_id: 'req', replayed: false, cards: [{ node_key: 'gn_1' }], account: accountRaw(true),
    }))
    const answer = await applyFirstAiRoleSetup('f', 'req', { ...notUsed, execution: { kind: 'assigned', providerId: 'a' } })
    await settle()
    expect(apiFake.sequence().filter(request => request !== 'GET /api/v1/me/capabilities')).toEqual(['POST /api/v1/flows/f/ai-roles/first-setup'])
    expect(apiFake.requests[0].body).toEqual({
      request_id: 'req',
      roles: { instruction: { kind: 'not_used' }, execution: { kind: 'assigned', provider_id: 'a' }, review: { kind: 'not_used' } },
    })
    expect(answer).toMatchObject({ flowId: 'f', requestId: 'req', replayed: false, cardKeys: ['gn_1'], account: { setupCompleted: true } })
  })

  it('first setup refused while cards run names the cards and keeps the code', async () => {
    apiFake.on('POST /api/v1/flows/:id/ai-roles/first-setup', httpError(409, {
      ok: false,
      error: {
        code: 'ai_role_setup_cards_running', message: 'x',
        params: { flow_id: 'f', cards: [{ node_key: 'gn_1', label: '작업' }, { node_key: 'gn_2', label: null }] },
      },
    }))
    const failure = await applyFirstAiRoleSetup('f', 'req', notUsed).catch((error) => error)
    expect(failure.code).toBe('ai_role_setup_cards_running')
    expect(failure.message).toContain('작업, gn_2')
  })

  it('keeps deleted identity/name and marks it as missing without auto-selection', async () => {
    const raw = accountRaw(true, 0)
    raw.roles.execution = { state: 'assigned_unavailable', value: { kind: 'assigned', provider_id: 'gone' }, display_name: 'Original', cause: 'deleted' } as any
    apiFake.on(`GET ${ROLES_PATH}`, apiFake.ok(raw))
    expect((await getMyAiRoles()).roles.execution).toMatchObject({ value: { kind: 'assigned', providerId: 'gone' }, displayName: 'Original', cause: 'deleted' })
    const { wrapper } = await mountApp(AiRoleSelect, {
      props: { modelValue: { kind: 'assigned', providerId: 'gone' }, providers: [], label: 'AI', displayName: 'Original', state: 'assigned_unavailable' },
    })
    expect((wrapper.get('select').element as HTMLSelectElement).value).toBe('assigned:gone')
    expect(wrapper.text()).toContain('Original')
    expect(wrapper.find('[role="img"]').exists()).toBe(true)
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
  })

  it('uses only a disabled placeholder for unset and returns object values for choices', async () => {
    const { wrapper } = await mountApp(AiRoleSelect, { props: { modelValue: null, providers: [{ id: 'a', name: 'None' }], label: 'AI' } })
    expect(wrapper.get('option[value=""]').attributes('disabled')).toBeDefined()
    expect(wrapper.get('option[value="assigned:a"]').text()).toBe('None')
    await wrapper.get('select').setValue('assigned:a')
    await wrapper.get('select').setValue('not_used')
    expect(wrapper.emitted('update:modelValue')).toEqual([[{ kind: 'assigned', providerId: 'a' }], [{ kind: 'not_used' }]])
  })

  it('opening settings only reads; saves only complete values and preserves input on failure', async () => {
    apiFake.on(`GET ${ROLES_PATH}`, apiFake.ok(accountRaw()))
    const put = apiFake.on(`PUT ${ROLES_PATH}`, httpError(409, { detail: { code: 'ai_roles_unavailable' } }))
    const { wrapper } = await mountApp(AiRoleDefaultsSection)
    await settle()
    expect(wrapper.findAll('select')).toHaveLength(3)
    expect(wrapper.get('button').attributes('disabled')).toBeDefined()
    expect(put.requests).toHaveLength(0)
    for (const select of wrapper.findAll('select')) await select.setValue('not_used')
    await wrapper.get('button').trigger('click'); await settle()
    expect(wrapper.findAll('select').map((item) => (item.element as HTMLSelectElement).value)).toEqual(['not_used', 'not_used', 'not_used'])
    expect(wrapper.find('[data-test="inspector-failure-icon"]').exists()).toBe(true)
    apiFake.on(`PUT ${ROLES_PATH}`, apiFake.ok(accountRaw(true)))
    await wrapper.get('button').trigger('click'); await settle()
    expect(apiFake.requests.filter((r) => r.method === 'PUT' && r.path === ROLES_PATH)).toHaveLength(2)
  })
})

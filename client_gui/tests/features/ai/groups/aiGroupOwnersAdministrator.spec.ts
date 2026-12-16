import type { VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { mountApp } from '@testkit/mount/mountApp'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { registerAppMessages } from '@/app/i18n'
import AiGroupsPanel from '@/features/ai/groups/AiGroupsPanel.vue'
import { addAiGroupMember, updateAiGroup } from '@/features/ai/api'
import type { AiGroup, AiOwnerScope, AiRoleProfiles, ProviderItem } from '@/features/ai/types'

registerAppMessages(i18n)

const systemAi: ProviderItem[] = [
  { id: 'sys1', name: 'System Sonnet', exec_type: 'cli', kind: 'claude', enabled: true, owner_scope: 'system' },
]
const myAi: ProviderItem[] = [
  { id: 'mine1', name: 'My Codex', exec_type: 'cli', kind: 'codex', enabled: true, owner_scope: 'user' },
]

function group(id: string, owner: AiOwnerScope, canEdit: boolean, type: 'general' | 'role' = 'general'): AiGroup {
  return {
    ai_group_id: id, group_type: type, owner_scope: owner, can_edit: canEdit, name: id, description: null,
    enabled: true, is_default: false, members: [], roles: [], supervisor: null, member_count: 0, role_count: 0, status: 'empty',
  }
}

const roleProfiles = (id: string): AiRoleProfiles => ({
  ai_group_id: id,
  items: [{ type_key: 'common', position: 0, roles: { instruction: { kind: 'unset' }, execution: { kind: 'unset' }, review: { kind: 'unset' } } }],
  review_counts: {},
})

const groupIdOf = (path: string) => path.split('/')[4] ?? ''
const sentTo = (method: string, path: string) => apiFake.requests.filter((r) => r.method === method && r.path === path)
const lastBody = (method: string, path: string) => {
  const list = sentTo(method, path)
  return list[list.length - 1]?.body
}

async function panel(groups: AiGroup[]): Promise<VueWrapper> {
  const { wrapper } = await mountApp(AiGroupsPanel, {
    props: { providers: systemAi, ownProviders: myAi, initialGroups: groups },
  })
  return wrapper
}

async function typeName(name: string) {
  const input = document.querySelector('#ai-group-edit-name') as HTMLInputElement
  input.value = name
  input.dispatchEvent(new Event('input', { bubbles: true }))
  await settle()
}

const primary = () => document.querySelector('.dialog-actions .ui-btn--primary') as HTMLButtonElement
const head = (wrapper: VueWrapper) => wrapper.get('.group-detail-head h2').text()
const roleOption = () => document.querySelector('#ai-group-edit-type option[value="role"]') as HTMLOptionElement

beforeEach(() => {
  serveSeededUserRefresh()
  apiFake.on('GET /api/v1/ai-groups/:id/role-profiles', (request) => apiFake.ok(roleProfiles(groupIdOf(request.path))))
  apiFake.on('GET /api/v1/ai-groups/:id/role-profile-options', apiFake.ok({
    types: [], providers: [], review_count_choices: [0, 1], review_count_default: 0,
  }))
})

afterEach(() => setCurrentUserWithCaps(null))

describe('an administrator', () => {
  beforeEach(() => setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true }))

  it.each([
    ['system', undefined],
    ['user', 'user'],
  ] as const)('creates a group with the owner picked in the dialog (sends %s)', async (sendOwner, pick) => {
    apiFake.on('POST /api/v1/ai-groups', apiFake.ok(group('created', sendOwner, true)))
    const wrapper = await panel([group('shared', 'system', true)])
    await settle()

    await wrapper.get('.detail-actions button').trigger('click'); await settle()
    const radios = Array.from(document.querySelectorAll<HTMLInputElement>('.owner-choice input[type="radio"]'))
    expect(radios.map((r) => r.value)).toEqual(['system', 'user'])
    expect(radios.find((r) => r.checked)?.value).toBe('system')
    if (pick) {
      const radio = radios.find((r) => r.value === pick)!
      radio.checked = true
      radio.dispatchEvent(new Event('change', { bubbles: true }))
      await settle()
    }
    await typeName('Team')
    primary().click(); await settle()
    expect(lastBody('POST', '/api/v1/ai-groups')).toEqual({ name: 'Team', group_type: 'general', owner_scope: sendOwner })
  })

  it('judges "a role group already exists" per owner in the creation dialog', async () => {
    const wrapper = await panel([group('shared-roles', 'system', true, 'role')])
    await settle()

    await wrapper.get('.detail-actions button').trigger('click'); await settle()
    expect(roleOption().disabled).toBe(true)
    const mine = document.querySelector<HTMLInputElement>('.owner-choice input[value="user"]')!
    mine.checked = true
    mine.dispatchEvent(new Event('change', { bubbles: true }))
    await settle()
    expect(roleOption().disabled).toBe(false)
  })

  it('keeps each owner\'s 409 role recovery apart: my conflict does not release the unread shared one', async () => {
    apiFake.on('POST /api/v1/ai-groups', httpError(409, { error: { code: 'ai_role_group_exists', message: 'role exists' } }))
    apiFake.on('GET /api/v1/ai-groups',
      httpError(500, { error: { code: 'lookup_failed', message: 'lookup offline' } }),
      apiFake.ok({ items: [group('shared', 'system', true), group('my-roles', 'user', true, 'role')] }),
      apiFake.ok({ items: [group('shared', 'system', true), group('shared-roles', 'system', true, 'role'), group('my-roles', 'user', true, 'role')] }))
    const wrapper = await panel([group('shared', 'system', true)])
    await settle()
    const pickOwner = async (owner: AiOwnerScope) => {
      const radio = document.querySelector<HTMLInputElement>(`.owner-choice input[value="${owner}"]`)!
      radio.checked = true
      radio.dispatchEvent(new Event('change', { bubbles: true }))
      await settle()
    }

    // 1. Shared role group: 409, and the follow-up read fails.
    await wrapper.get('.role-entry button').trigger('click'); await settle()
    await typeName('Shared roles')
    primary().click(); await settle()
    expect(lastBody('POST', '/api/v1/ai-groups')).toEqual({ name: 'Shared roles', group_type: 'role', owner_scope: 'system' })
    await waitUntil(() => wrapper.find('.role-entry[role="alert"]').exists())
    expect(wrapper.get('.role-entry[role="alert"]').text()).toContain('lookup offline')

    // 2. My role group: also 409; this read finds mine only.
    await wrapper.get('.detail-actions button').trigger('click'); await settle()
    expect(roleOption().disabled).toBe(true)
    await pickOwner('user')
    expect(roleOption().disabled).toBe(false)
    const type = document.querySelector('#ai-group-edit-type') as HTMLSelectElement
    type.value = 'role'
    type.dispatchEvent(new Event('change', { bubbles: true }))
    await typeName('My roles')
    primary().click(); await settle()
    expect(lastBody('POST', '/api/v1/ai-groups')).toEqual({ name: 'My roles', group_type: 'role', owner_scope: 'user' })
    await waitUntil(() => wrapper.find('.role-entry[role="alert"]').exists()
      && wrapper.get('.role-entry[role="alert"]').text().includes('다시 조회'))
    expect(head(wrapper)).toBe('my-roles')
    // Mine is released, the shared one is still unread: the notice stays and the shared role type stays off.
    await wrapper.get('.detail-actions button').trigger('click'); await settle()
    expect(roleOption().disabled).toBe(true)
    await pickOwner('user')
    expect(roleOption().disabled).toBe(true)
    ;(document.querySelector('.dialog-actions .ui-btn--secondary') as HTMLButtonElement).click(); await settle()

    // 3. Retry reads only; the shared role group is found and the notice goes away.
    await wrapper.get('.role-entry button').trigger('click')
    await waitUntil(() => !wrapper.find('.role-entry').exists())
    expect(sentTo('POST', '/api/v1/ai-groups')).toHaveLength(2)
    expect(sentTo('GET', '/api/v1/ai-groups')).toHaveLength(3)
    expect(wrapper.findAll('.group-index-item').map((item) => item.find('b').text())).toEqual(['shared', 'shared-roles', 'my-roles'])
  })

  it('edits both the shared and own groups, and offers system AI only in the shared one', async () => {
    const wrapper = await panel([group('shared', 'system', true), group('mine', 'user', true)])
    await settle()

    expect(wrapper.find('.head-actions .ui-toggle').exists()).toBe(true)
    await wrapper.findAll('.block-head .block-action')[0].trigger('click')
    expect(Array.from(document.querySelectorAll('.menu-item b')).map((el) => el.textContent)).toEqual(['System Sonnet'])
    document.body.click(); await settle()

    await wrapper.findAll('.group-index-item')[1].trigger('click'); await settle()
    expect(wrapper.find('.head-actions .ui-toggle').exists()).toBe(true)
    expect(wrapper.find('.head-actions .danger-icon').exists()).toBe(true)
  })
})

describe('server refusals read as words', () => {
  it.each(['ko', 'en', 'ja'] as const)('has the new codes in %s', (locale) => {
    for (const code of ['ai_group_system_ai_only', 'ai_group_edit_forbidden', 'ai_group_owner_scope_invalid']) {
      expect(i18n.global.te(`gui.ai.errors.${code}`, locale)).toBe(true)
    }
    for (const key of ['owner_scope', 'owner_system', 'owner_user', 'role_used_mine', 'role_not_used_mine']) {
      expect(i18n.global.te(`gui.role_profiles.${key}`, locale)).toBe(true)
    }
  })

  it('turns 422 ai_group_system_ai_only and 403 ai_group_edit_forbidden into readable lines', async () => {
    await mountApp(AiGroupsPanel, { props: { providers: [], initialGroups: [] }, locale: 'ko' })
    apiFake.on('POST /api/v1/ai-groups/:id/members', httpError(422, { error: { code: 'ai_group_system_ai_only', message: 'x' } }))
    await expect(addAiGroupMember('shared', 'mine1')).rejects.toMatchObject({
      code: 'ai_group_system_ai_only',
      message: '공용 그룹에는 시스템 AI만 넣을 수 있습니다. 내 AI는 내 그룹에 넣으세요.',
    })
    apiFake.on('PUT /api/v1/ai-groups/:id', httpError(403, { error: { code: 'ai_group_edit_forbidden', message: 'x' } }))
    await expect(updateAiGroup('shared', { name: 'x' })).rejects.toMatchObject({
      code: 'ai_group_edit_forbidden',
      message: '이 AI 그룹을 고칠 권한이 없습니다.',
    })
  })

  it('shows the refusal on the panel when adding my AI to a shared group fails', async () => {
    setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
    apiFake.on('POST /api/v1/ai-groups/:id/members', httpError(422, { error: { code: 'ai_group_system_ai_only' } }))
    const { wrapper } = await mountApp(AiGroupsPanel, {
      // An older list could still hand a user's AI without owner info; the server's refusal must read well.
      props: { providers: [{ id: 'mine1', name: 'My Codex', exec_type: 'cli', kind: 'codex', enabled: true }], initialGroups: [group('shared', 'system', true)] },
    })
    await settle()
    await wrapper.findAll('.block-head .block-action')[0].trigger('click')
    ;(document.querySelector('.menu-item') as HTMLButtonElement).click(); await settle()
    await waitUntil(() => wrapper.find('.panel-error-alert').exists())
    expect(wrapper.get('.panel-error-alert').text()).toBe('공용 그룹에는 시스템 AI만 넣을 수 있습니다. 내 AI는 내 그룹에 넣으세요.')
  })
})

import type { VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { apiFake } from '@testkit/network/apiFake'
import { mountApp } from '@testkit/mount/mountApp'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import AiGroupsPanel from '@/features/ai/groups/AiGroupsPanel.vue'
import type { AiGroup, AiOwnerScope, AiRoleProfiles, ProviderItem } from '@/features/ai/types'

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

beforeEach(() => {
  serveSeededUserRefresh()
  apiFake.on('GET /api/v1/ai-groups/:id/role-profiles', (request) => apiFake.ok(roleProfiles(groupIdOf(request.path))))
  apiFake.on('GET /api/v1/ai-groups/:id/role-profile-options', apiFake.ok({
    types: [], providers: [], review_count_choices: [0, 1], review_count_default: 0,
  }))
})

afterEach(() => setCurrentUserWithCaps(null))

describe('a non-administrator', () => {
  beforeEach(() => setCurrentUserWithCaps({ username: 'member', email: null, isAdmin: false }))

  it('sees the shared group read-only and edits only their own group, told apart by building / person', async () => {
    const wrapper = await panel([group('shared', 'system', false), group('mine', 'user', true)])
    await settle()

    const items = wrapper.findAll('.group-index-item')
    expect(items[0].find('.owner-mark').classes()).toContain('system')
    expect(items[0].find('.owner-mark').attributes('aria-label')).toBe('공용 그룹')
    expect(items[0].text()).toContain('공용 그룹 · 일반 그룹')
    expect(items[1].find('.owner-mark').classes()).toContain('user')
    expect(items[1].text()).toContain('내 그룹 · 일반 그룹')
    expect(wrapper.find('.detail-actions button').exists()).toBe(true)

    // Shared: every control is off, no edit or delete.
    expect(head(wrapper)).toBe('shared')
    expect(wrapper.get('.owner-line').text()).toBe('공용 그룹')
    expect(wrapper.find('.head-actions .ui-toggle').exists()).toBe(false)
    expect(wrapper.find('.head-actions .danger-icon').exists()).toBe(false)
    expect(wrapper.find('.block-head .block-action').exists()).toBe(false)

    // Mine: switch, edit, delete and member / role buttons.
    await items[1].trigger('click'); await settle()
    expect(wrapper.get('.owner-line').text()).toBe('내 그룹')
    expect(wrapper.find('.head-actions .ui-toggle').exists()).toBe(true)
    expect(wrapper.find('.head-actions .danger-icon').exists()).toBe(true)
    expect(wrapper.findAll('.block-head .block-action')).toHaveLength(2)
  })

  it('creates their own group without an owner field, then edits and deletes it', async () => {
    const created = group('new-mine', 'user', true)
    apiFake.on('POST /api/v1/ai-groups', apiFake.ok(created))
    apiFake.on('PUT /api/v1/ai-groups/:id', apiFake.ok({ ...created, name: 'renamed' }))
    apiFake.on('DELETE /api/v1/ai-groups/:id', apiFake.ok())
    const wrapper = await panel([group('shared', 'system', false)])
    await settle()

    await wrapper.get('.detail-actions button').trigger('click'); await settle()
    expect(document.querySelector('.owner-choice')).toBeNull()
    await typeName('My team')
    primary().click(); await settle()
    expect(lastBody('POST', '/api/v1/ai-groups')).toEqual({ name: 'My team', group_type: 'general', owner_scope: 'user' })
    expect(head(wrapper)).toBe('new-mine')

    await wrapper.get(`.head-actions [aria-label="${i18n.global.t('gui.common.edit')}"]`).trigger('click'); await settle()
    await typeName('renamed')
    primary().click(); await settle()
    // The owner is never sent on an edit.
    expect(lastBody('PUT', '/api/v1/ai-groups/new-mine')).toEqual({ name: 'renamed', group_type: 'general' })

    await wrapper.get('.head-actions .danger-icon').trigger('click'); await settle()
    ;(document.querySelector('.ui-confirm-actions .ui-btn--danger') as HTMLButtonElement).click(); await settle()
    expect(sentTo('DELETE', '/api/v1/ai-groups/new-mine')).toHaveLength(1)
  })

  it('makes their own role group from the notice when there is none at all, and may edit and delete it', async () => {
    const created = { ...group('my-roles', 'user', true, 'role'), name: 'My roles' }
    apiFake.on('POST /api/v1/ai-groups', apiFake.ok(created))
    apiFake.on('PUT /api/v1/ai-groups/:id', apiFake.ok({ ...created, name: 'Renamed roles' }))
    apiFake.on('DELETE /api/v1/ai-groups/:id', apiFake.ok())
    const wrapper = await panel([group('shared', 'system', false)])
    await settle()

    await wrapper.get('.role-entry button').trigger('click'); await settle()
    expect((document.querySelector('#ai-group-edit-type') as HTMLSelectElement).value).toBe('role')
    await typeName('My roles')
    primary().click(); await settle()
    expect(lastBody('POST', '/api/v1/ai-groups')).toEqual({ name: 'My roles', group_type: 'role', owner_scope: 'user' })
    expect(head(wrapper)).toBe('My roles')
    await waitUntil(() => wrapper.findAll('.role-matrix select').length > 0)
    expect(wrapper.find('.role-matrix').exists()).toBe(true)
    expect(wrapper.findAll('.role-matrix select').some((s) => s.attributes('disabled') === undefined)).toBe(true)

    // Edit my role group: the request targets my-roles and never carries the owner.
    await wrapper.get('.role-head-actions .ui-btn--secondary').trigger('click'); await settle()
    expect((document.querySelector('#ai-group-edit-name') as HTMLInputElement).value).toBe('My roles')
    await typeName('Renamed roles')
    primary().click(); await settle()
    expect(sentTo('PUT', '/api/v1/ai-groups/my-roles')).toHaveLength(1)
    expect(lastBody('PUT', '/api/v1/ai-groups/my-roles')).toEqual({ name: 'Renamed roles', group_type: 'role' })
    expect(head(wrapper)).toBe('Renamed roles')
    expect(document.querySelector('#ai-group-edit-name')).toBeNull()

    // Delete it after confirming: the request targets my-roles and the group leaves the list.
    await wrapper.get('.role-head-actions .danger-icon').trigger('click'); await settle()
    ;(document.querySelector('.ui-confirm-actions .ui-btn--danger') as HTMLButtonElement).click(); await settle()
    expect(sentTo('DELETE', '/api/v1/ai-groups/my-roles')).toHaveLength(1)
    expect(wrapper.findAll('.group-index-item').map((item) => item.find('b').text())).toEqual(['shared'])
    expect(head(wrapper)).toBe('shared')
    expect(wrapper.find('.role-entry button').exists()).toBe(true)
  })

  it('keeps the shared role group read-only and allows its own role group when only the shared one exists', async () => {
    const wrapper = await panel([group('shared-roles', 'system', false, 'role')])
    await settle()
    await waitUntil(() => wrapper.findAll('.role-matrix select').length > 0)

    expect(head(wrapper)).toBe('shared-roles')
    expect(wrapper.find('.role-entry').exists()).toBe(false)
    expect(wrapper.find('.role-head-actions').exists()).toBe(false)
    expect(wrapper.findAll('.role-matrix select').every((s) => s.attributes('disabled') !== undefined)).toBe(true)
    // Only the shared role group: no line is added.
    expect(wrapper.find('.role-usage-note').exists()).toBe(false)

    // The shared role group does not block my own one.
    await wrapper.get('.detail-actions button').trigger('click'); await settle()
    expect((document.querySelector('#ai-group-edit-type option[value="role"]') as HTMLOptionElement).disabled).toBe(false)
  })

  it('opens on my role group and says which role group my cards use when both exist', async () => {
    const wrapper = await panel([group('general', 'user', true), group('shared-roles', 'system', false, 'role'), group('my-roles', 'user', true, 'role')])
    await settle()

    expect(head(wrapper)).toBe('my-roles')
    expect(wrapper.get('.role-usage-note').text()).toBe('내 카드에는 이 그룹을 씁니다.')
    await wrapper.findAll('.group-index-item')[1].trigger('click'); await settle()
    expect(head(wrapper)).toBe('shared-roles')
    expect(wrapper.get('.role-usage-note').text()).toBe('내 역할 그룹이 있어 내 카드에는 쓰이지 않습니다.')

    // My role group exists: the role type is off for my next group.
    await wrapper.get('.detail-actions button').trigger('click'); await settle()
    expect((document.querySelector('#ai-group-edit-type option[value="role"]') as HTMLOptionElement).disabled).toBe(true)
  })

  it('offers system AI and my AI in my group (system AI only would be the shared one)', async () => {
    const wrapper = await panel([group('mine', 'user', true)])
    await settle()

    await wrapper.findAll('.block-head .block-action')[0].trigger('click')
    expect(Array.from(document.querySelectorAll('.menu-item b')).map((el) => el.textContent)).toEqual(['System Sonnet', 'My Codex'])
  })
})

import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@shared/i18n'
import * as transport from '@shared/api'
import { registerAppMessages } from '@/app/i18n'
import { setCurrentUserWithCaps as setCurrentUser } from '../../helpers/capabilities'
import AiGroupsPanel from '@/features/ai/groups/AiGroupsPanel.vue'
import * as api from '@/features/ai/api'
import type { AiGroup, AiOwnerScope, AiRoleProfiles, ProviderItem } from '@/features/ai/types'

registerAppMessages(i18n)

// F90-50 (화면 — AI 그룹: 내 그룹 만들기·고치기와 공용/내 그룹 표시). After F90-49 the list holds the administrator's
// shared groups (owner_scope system) and the viewer's own groups (owner_scope user), each with the viewer's can_edit.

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

const wrappers: ReturnType<typeof mount>[] = []
function panel(groups: AiGroup[]) {
  const wrapper = mount(AiGroupsPanel, {
    props: { providers: systemAi, ownProviders: myAi, initialGroups: groups },
    attachTo: document.body,
    global: { plugins: [i18n] },
  })
  wrappers.push(wrapper)
  return wrapper
}

async function typeName(name: string) {
  const input = document.querySelector('#ai-group-edit-name') as HTMLInputElement
  input.value = name
  input.dispatchEvent(new Event('input', { bubbles: true }))
  await flushPromises()
}

const primary = () => document.querySelector('.dialog-actions .ui-btn--primary') as HTMLButtonElement
const head = (wrapper: ReturnType<typeof panel>) => wrapper.get('.group-detail-head h2').text()

beforeEach(() => {
  vi.restoreAllMocks()
  i18n.global.locale.value = 'ko'
  vi.spyOn(api, 'getAiRoleProfiles').mockImplementation(async (id) => roleProfiles(id))
  vi.spyOn(api, 'getAiRoleProfileOptions').mockResolvedValue({ types: [], providers: [], review_count_choices: [0, 1], review_count_default: 0 })
})

afterEach(async () => {
  wrappers.splice(0).forEach((wrapper) => wrapper.unmount())
  setCurrentUser(null)
  document.body.innerHTML = ''
  await flushPromises()
})

describe('F90-50 a non-administrator', () => {
  beforeEach(() => setCurrentUser({ username: 'member', email: null, isAdmin: false }))

  it('sees the shared group read-only and edits only their own group, told apart by building / person', async () => {
    const wrapper = panel([group('shared', 'system', false), group('mine', 'user', true)])
    await flushPromises()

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
    await items[1].trigger('click')
    expect(wrapper.get('.owner-line').text()).toBe('내 그룹')
    expect(wrapper.find('.head-actions .ui-toggle').exists()).toBe(true)
    expect(wrapper.find('.head-actions .danger-icon').exists()).toBe(true)
    expect(wrapper.findAll('.block-head .block-action')).toHaveLength(2)
  })

  it('creates their own group without an owner field, then edits and deletes it', async () => {
    const created = group('new-mine', 'user', true)
    const create = vi.spyOn(api, 'createAiGroup').mockResolvedValue(created)
    const update = vi.spyOn(api, 'updateAiGroup').mockResolvedValue({ ...created, name: 'renamed' })
    const remove = vi.spyOn(api, 'deleteAiGroup').mockResolvedValue()
    const wrapper = panel([group('shared', 'system', false)])
    await flushPromises()

    await wrapper.get('.detail-actions button').trigger('click'); await flushPromises()
    expect(document.querySelector('.owner-choice')).toBeNull()
    await typeName('My team')
    primary().click(); await flushPromises()
    expect(create).toHaveBeenCalledWith({ name: 'My team', group_type: 'general', owner_scope: 'user' })
    expect(head(wrapper)).toBe('new-mine')

    await wrapper.get(`.head-actions [aria-label="${i18n.global.t('gui.common.edit')}"]`).trigger('click'); await flushPromises()
    await typeName('renamed')
    primary().click(); await flushPromises()
    // The owner is never sent on an edit.
    expect(update).toHaveBeenCalledWith('new-mine', { name: 'renamed', group_type: 'general' })

    await wrapper.get('.head-actions .danger-icon').trigger('click')
    ;(document.querySelector('.ui-confirm-actions .ui-btn--danger') as HTMLButtonElement).click(); await flushPromises()
    expect(remove).toHaveBeenCalledWith('new-mine')
  })

  it('makes their own role group from the notice when there is none at all, and may edit and delete it', async () => {
    const created = group('my-roles', 'user', true, 'role')
    const create = vi.spyOn(api, 'createAiGroup').mockResolvedValue(created)
    const update = vi.spyOn(api, 'updateAiGroup').mockResolvedValue({ ...created, name: 'Renamed roles' })
    const remove = vi.spyOn(api, 'deleteAiGroup').mockResolvedValue()
    const wrapper = panel([group('shared', 'system', false)])
    await flushPromises()

    await wrapper.get('.role-entry button').trigger('click'); await flushPromises()
    expect((document.querySelector('#ai-group-edit-type') as HTMLSelectElement).value).toBe('role')
    await typeName('My roles')
    primary().click(); await flushPromises()
    expect(create).toHaveBeenCalledWith({ name: 'My roles', group_type: 'role', owner_scope: 'user' })
    expect(head(wrapper)).toBe('my-roles')
    expect(wrapper.find('.role-matrix').exists()).toBe(true)
    expect(wrapper.findAll('.role-matrix select').some((s) => s.attributes('disabled') === undefined)).toBe(true)

    // Edit my role group: the request targets my-roles and never carries the owner.
    await wrapper.get('.role-head-actions .ui-btn--secondary').trigger('click'); await flushPromises()
    expect((document.querySelector('#ai-group-edit-name') as HTMLInputElement).value).toBe('My roles')
    await typeName('Renamed roles')
    primary().click(); await flushPromises()
    expect(update).toHaveBeenCalledTimes(1)
    expect(update).toHaveBeenCalledWith('my-roles', { name: 'Renamed roles', group_type: 'role' })
    expect(head(wrapper)).toBe('Renamed roles')
    expect(document.querySelector('#ai-group-edit-name')).toBeNull()

    // Delete it after confirming: the request targets my-roles and the group leaves the list.
    await wrapper.get('.role-head-actions .danger-icon').trigger('click'); await flushPromises()
    ;(document.querySelector('.ui-confirm-actions .ui-btn--danger') as HTMLButtonElement).click(); await flushPromises()
    expect(remove).toHaveBeenCalledTimes(1)
    expect(remove).toHaveBeenCalledWith('my-roles')
    expect(wrapper.findAll('.group-index-item').map((item) => item.find('b').text())).toEqual(['shared'])
    expect(head(wrapper)).toBe('shared')
    expect(wrapper.find('.role-entry button').exists()).toBe(true)
  })

  it('keeps the shared role group read-only and allows its own role group when only the shared one exists', async () => {
    const wrapper = panel([group('shared-roles', 'system', false, 'role')])
    await flushPromises()

    expect(head(wrapper)).toBe('shared-roles')
    expect(wrapper.find('.role-entry').exists()).toBe(false)
    expect(wrapper.find('.role-head-actions').exists()).toBe(false)
    expect(wrapper.findAll('.role-matrix select').every((s) => s.attributes('disabled') !== undefined)).toBe(true)
    // Only the shared role group: no line is added.
    expect(wrapper.find('.role-usage-note').exists()).toBe(false)

    // The shared role group does not block my own one.
    await wrapper.get('.detail-actions button').trigger('click'); await flushPromises()
    expect((document.querySelector('#ai-group-edit-type option[value="role"]') as HTMLOptionElement).disabled).toBe(false)
  })

  it('opens on my role group and says which role group my cards use when both exist', async () => {
    const wrapper = panel([group('general', 'user', true), group('shared-roles', 'system', false, 'role'), group('my-roles', 'user', true, 'role')])
    await flushPromises()

    expect(head(wrapper)).toBe('my-roles')
    expect(wrapper.get('.role-usage-note').text()).toBe('내 카드에는 이 그룹을 씁니다.')
    await wrapper.findAll('.group-index-item')[1].trigger('click')
    expect(head(wrapper)).toBe('shared-roles')
    expect(wrapper.get('.role-usage-note').text()).toBe('내 역할 그룹이 있어 내 카드에는 쓰이지 않습니다.')

    // My role group exists: the role type is off for my next group.
    await wrapper.get('.detail-actions button').trigger('click'); await flushPromises()
    expect((document.querySelector('#ai-group-edit-type option[value="role"]') as HTMLOptionElement).disabled).toBe(true)
  })

  it('offers system AI and my AI in my group (system AI only would be the shared one)', async () => {
    const wrapper = panel([group('mine', 'user', true)])
    await flushPromises()

    await wrapper.findAll('.block-head .block-action')[0].trigger('click')
    expect(Array.from(document.querySelectorAll('.menu-item b')).map((el) => el.textContent)).toEqual(['System Sonnet', 'My Codex'])
  })
})

describe('F90-50 an administrator', () => {
  beforeEach(() => setCurrentUser({ username: 'admin', email: null, isAdmin: true }))

  it.each([
    ['system', undefined],
    ['user', 'user'],
  ] as const)('picks 공용 그룹 / 내 그룹 when creating (sends %s)', async (sent, pick) => {
    const create = vi.spyOn(api, 'createAiGroup').mockResolvedValue(group('created', sent, true))
    const wrapper = panel([group('shared', 'system', true)])
    await flushPromises()

    await wrapper.get('.detail-actions button').trigger('click'); await flushPromises()
    const radios = Array.from(document.querySelectorAll<HTMLInputElement>('.owner-choice input[type="radio"]'))
    expect(radios.map((r) => r.value)).toEqual(['system', 'user'])
    expect(radios.find((r) => r.checked)?.value).toBe('system')
    if (pick) {
      const radio = radios.find((r) => r.value === pick)!
      radio.checked = true
      radio.dispatchEvent(new Event('change', { bubbles: true }))
      await flushPromises()
    }
    await typeName('Team')
    primary().click(); await flushPromises()
    expect(create).toHaveBeenCalledWith({ name: 'Team', group_type: 'general', owner_scope: sent })
  })

  it('judges "a role group already exists" per owner in the creation dialog', async () => {
    const wrapper = panel([group('shared-roles', 'system', true, 'role')])
    await flushPromises()

    await wrapper.get('.detail-actions button').trigger('click'); await flushPromises()
    const roleOption = () => document.querySelector('#ai-group-edit-type option[value="role"]') as HTMLOptionElement
    expect(roleOption().disabled).toBe(true)
    const mine = document.querySelector<HTMLInputElement>('.owner-choice input[value="user"]')!
    mine.checked = true
    mine.dispatchEvent(new Event('change', { bubbles: true }))
    await flushPromises()
    expect(roleOption().disabled).toBe(false)
  })

  it('keeps each owner\'s 409 role recovery apart: my conflict does not release the unread shared one', async () => {
    const conflict = () => new api.AiRequestError('role exists', 'ai_role_group_exists', [])
    const create = vi.spyOn(api, 'createAiGroup').mockRejectedValue(conflict())
    const list = vi.spyOn(api, 'listAiGroups')
      .mockRejectedValueOnce(new Error('lookup offline'))
      .mockResolvedValueOnce([group('shared', 'system', true), group('my-roles', 'user', true, 'role')])
      .mockResolvedValueOnce([group('shared', 'system', true), group('shared-roles', 'system', true, 'role'), group('my-roles', 'user', true, 'role')])
    const wrapper = panel([group('shared', 'system', true)])
    await flushPromises()
    const roleOption = () => document.querySelector('#ai-group-edit-type option[value="role"]') as HTMLOptionElement
    const pickOwner = async (owner: AiOwnerScope) => {
      const radio = document.querySelector<HTMLInputElement>(`.owner-choice input[value="${owner}"]`)!
      radio.checked = true
      radio.dispatchEvent(new Event('change', { bubbles: true }))
      await flushPromises()
    }

    // 1. Shared role group: 409, and the follow-up read fails.
    await wrapper.get('.role-entry button').trigger('click'); await flushPromises()
    await typeName('Shared roles')
    primary().click(); await flushPromises()
    expect(create).toHaveBeenLastCalledWith({ name: 'Shared roles', group_type: 'role', owner_scope: 'system' })
    expect(wrapper.get('.role-entry[role="alert"]').text()).toContain('lookup offline')

    // 2. My role group: also 409; this read finds mine only.
    await wrapper.get('.detail-actions button').trigger('click'); await flushPromises()
    expect(roleOption().disabled).toBe(true)
    await pickOwner('user')
    expect(roleOption().disabled).toBe(false)
    const type = document.querySelector('#ai-group-edit-type') as HTMLSelectElement
    type.value = 'role'
    type.dispatchEvent(new Event('change', { bubbles: true }))
    await typeName('My roles')
    primary().click(); await flushPromises()
    expect(create).toHaveBeenLastCalledWith({ name: 'My roles', group_type: 'role', owner_scope: 'user' })
    expect(head(wrapper)).toBe('my-roles')
    // Mine is released, the shared one is still unread: the notice stays and the shared role type stays off.
    expect(wrapper.get('.role-entry[role="alert"]').text()).toContain('다시 조회')
    await wrapper.get('.detail-actions button').trigger('click'); await flushPromises()
    expect(roleOption().disabled).toBe(true)
    await pickOwner('user')
    expect(roleOption().disabled).toBe(true)
    ;(document.querySelector('.dialog-actions .ui-btn--secondary') as HTMLButtonElement).click(); await flushPromises()

    // 3. Retry reads only; the shared role group is found and the notice goes away.
    await wrapper.get('.role-entry button').trigger('click'); await flushPromises()
    expect(create).toHaveBeenCalledTimes(2)
    expect(list).toHaveBeenCalledTimes(3)
    expect(wrapper.find('.role-entry').exists()).toBe(false)
    expect(wrapper.findAll('.group-index-item').map((item) => item.find('b').text())).toEqual(['shared', 'shared-roles', 'my-roles'])
  })

  it('edits both the shared and own groups, and offers system AI only in the shared one', async () => {
    const wrapper = panel([group('shared', 'system', true), group('mine', 'user', true)])
    await flushPromises()

    expect(wrapper.find('.head-actions .ui-toggle').exists()).toBe(true)
    await wrapper.findAll('.block-head .block-action')[0].trigger('click')
    expect(Array.from(document.querySelectorAll('.menu-item b')).map((el) => el.textContent)).toEqual(['System Sonnet'])
    document.body.click(); await flushPromises()

    await wrapper.findAll('.group-index-item')[1].trigger('click')
    expect(wrapper.find('.head-actions .ui-toggle').exists()).toBe(true)
    expect(wrapper.find('.head-actions .danger-icon').exists()).toBe(true)
  })
})

describe('F90-50 server refusals read as words', () => {
  it.each(['ko', 'en', 'ja'] as const)('has the new codes in %s', (locale) => {
    for (const code of ['ai_group_system_ai_only', 'ai_group_edit_forbidden', 'ai_group_owner_scope_invalid']) {
      expect(i18n.global.te(`gui.ai.errors.${code}`, locale)).toBe(true)
    }
    for (const key of ['owner_scope', 'owner_system', 'owner_user', 'role_used_mine', 'role_not_used_mine']) {
      expect(i18n.global.te(`gui.role_profiles.${key}`, locale)).toBe(true)
    }
  })

  it('turns 422 ai_group_system_ai_only and 403 ai_group_edit_forbidden into readable lines', async () => {
    i18n.global.locale.value = 'ko'
    vi.spyOn(transport, 'postRequest').mockRejectedValueOnce({ response: { status: 422, data: { error: { code: 'ai_group_system_ai_only', message: 'x' } } } })
    await expect(api.addAiGroupMember('shared', 'mine1')).rejects.toMatchObject({
      code: 'ai_group_system_ai_only',
      message: '공용 그룹에는 시스템 AI만 넣을 수 있습니다. 내 AI는 내 그룹에 넣으세요.',
    })
    vi.spyOn(transport, 'putRequest').mockRejectedValueOnce({ response: { status: 403, data: { error: { code: 'ai_group_edit_forbidden', message: 'x' } } } })
    await expect(api.updateAiGroup('shared', { name: 'x' })).rejects.toMatchObject({
      code: 'ai_group_edit_forbidden',
      message: '이 AI 그룹을 고칠 권한이 없습니다.',
    })
  })

  it('shows the refusal on the panel when adding my AI to a shared group fails', async () => {
    setCurrentUser({ username: 'admin', email: null, isAdmin: true })
    vi.spyOn(transport, 'postRequest').mockRejectedValueOnce({ response: { status: 422, data: { error: { code: 'ai_group_system_ai_only' } } } })
    const wrapper = mount(AiGroupsPanel, {
      // An older list could still hand a user's AI without owner info; the server's refusal must read well.
      props: { providers: [{ id: 'mine1', name: 'My Codex', exec_type: 'cli', kind: 'codex', enabled: true }], initialGroups: [group('shared', 'system', true)] },
      attachTo: document.body,
      global: { plugins: [i18n] },
    })
    wrappers.push(wrapper)
    await flushPromises()
    await wrapper.findAll('.block-head .block-action')[0].trigger('click')
    ;(document.querySelector('.menu-item') as HTMLButtonElement).click(); await flushPromises()
    expect(wrapper.get('.panel-error-alert').text()).toBe('공용 그룹에는 시스템 AI만 넣을 수 있습니다. 내 AI는 내 그룹에 넣으세요.')
  })
})

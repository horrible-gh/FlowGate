import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { fakeClock } from '@testkit/time/fakeClock'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { waitUntil } from '@testkit/time/waitUntil'
import { mountApp } from '@testkit/mount/mountApp'
import { copy, initialProfiles, roleProfileServer, team } from '@testkit/seed/features/ai/roleProfileServer'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import AiGroupsPanel from '@/features/ai/groups/AiGroupsPanel.vue'
import AiSettingsView from '@/features/ai/AiSettingsView.vue'
import type { AiGroup } from '@/features/ai/types'
import type { VueWrapper } from '@vue/test-utils'

const requestsOf = (method: string, path: string): RecordedRequest[] => apiFake.requests.filter((r) => r.method === method && r.path === path)
const groupsPath = '/api/v1/ai-groups'
const listGets = (): RecordedRequest[] => requestsOf('GET', groupsPath)
const primary = () => document.querySelector('.dialog-actions .ui-btn--primary') as HTMLButtonElement
const nameInput = () => document.querySelector('#ai-group-edit-name') as HTMLInputElement

async function panel(groups: AiGroup[] = [team('general', 'general')]): Promise<VueWrapper> {
  const { wrapper } = await mountApp(AiGroupsPanel, { props: { providers: [], initialGroups: groups } })
  await settle()
  return wrapper
}

/** Opens the role creation from the entry, types the name and presses the primary button. */
async function submitRole(wrapper: VueWrapper): Promise<void> {
  await wrapper.get('.role-entry button').trigger('click'); await settle()
  expect(nameInput().value).toBe('')
  nameInput().value = 'My roles'
  nameInput().dispatchEvent(new Event('input', { bubbles: true })); await settle()
  expect((document.querySelector('#ai-group-edit-type') as HTMLSelectElement).value).toBe('role')
  primary().click(); await settle()
}

describe('creating a role group from the groups panel', () => {
  beforeEach(() => {
    setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
    serveSeededUserRefresh()
    roleProfileServer(initialProfiles())
  })
  afterEach(() => setCurrentUserWithCaps(null))

  it('prefers the real role type regardless of list order or group name', async () => {
    const wrapper = await panel([{ ...team('general', 'general'), name: 'AI 역할' }, team('actual', 'role')])
    expect(wrapper.get('.group-detail-head h2').text()).toBe('actual')
    expect(wrapper.findAll('.role-matrix-row')).toHaveLength(1)
    expect(wrapper.find('.role-entry').exists()).toBe(false)
    expect(requestsOf('GET', `${groupsPath}/actual/role-profiles`)).toHaveLength(1)
  })

  it.each([false, true])('offers role creation without writing on entry (empty=%s)', async (empty) => {
    const wrapper = await panel(empty ? [] : [team('general', 'general')])
    expect(wrapper.get('.role-entry').text()).toContain('AI 역할 그룹이 없습니다.')
    expect(wrapper.get('.role-entry button').text()).toBe('AI 역할 그룹 만들기')
    expect(wrapper.find('.role-matrix').exists()).toBe(false)
    expect(apiFake.sequence().filter((line) => line.startsWith('POST') || line.includes('role-profiles'))).toEqual([])
    if (!empty) expect(wrapper.findAll('.block')).toHaveLength(2)
  })

  it('selects delayed initial role data but preserves a clicked general group across refreshes', async () => {
    const wrapper = await panel([])
    await wrapper.setProps({ initialGroups: [team('a', 'general')] }); await settle()
    await wrapper.setProps({ initialGroups: [team('a', 'general'), team('roles', 'role')] }); await settle()
    expect(wrapper.find('.role-matrix').exists()).toBe(true)
    await wrapper.findAll('.group-index-item')[0].trigger('click'); await settle()
    await wrapper.setProps({ initialGroups: [team('roles', 'role'), team('a', 'general')] }); await settle()
    expect(wrapper.get('.group-detail-head h2').text()).toBe('a')
    expect(wrapper.find('.role-matrix').exists()).toBe(false)
    // Only a vanished selection permits automatic fallback again.
    await wrapper.setProps({ initialGroups: [team('b', 'general'), team('roles', 'role')] }); await settle()
    expect(wrapper.get('.group-detail-head h2').text()).toBe('roles')
  })

  it('treats a click on the already selected general group as an explicit choice', async () => {
    const wrapper = await panel()
    await wrapper.get('.group-index-item').trigger('click'); await settle()
    await wrapper.setProps({ initialGroups: [team('general', 'general'), team('roles', 'role')] }); await settle()
    expect(wrapper.get('.group-detail-head h2').text()).toBe('general')
  })

  it('creates once, waits for the real response ID, then mounts only the common row', async () => {
    const create = apiFake.hold()
    apiFake.on('POST /api/v1/ai-groups', create.reply)
    const original = team('general', 'general')
    const wrapper = await panel([original])
    await submitRole(wrapper)
    const posts = requestsOf('POST', groupsPath)
    expect(posts).toHaveLength(1)
    expect(posts[0].body).toEqual({ name: 'My roles', group_type: 'role', owner_scope: 'system' })
    expect(wrapper.find('.role-matrix').exists()).toBe(false)
    expect(primary().disabled).toBe(true)
    primary().click(); await settle()
    expect(requestsOf('POST', groupsPath)).toHaveLength(1)
    create.release(apiFake.ok(team('server-created-id', 'role'))); await settle()
    expect(wrapper.get('.group-detail-head h2').text()).toBe('server-created-id')
    expect(wrapper.findAll('.role-matrix-row')).toHaveLength(1)
    expect(nameInput()).toBeNull()
    expect(wrapper.emitted('changed')).toHaveLength(1)
    expect(apiFake.requests.filter((r) => r.method === 'PUT' && r.path.startsWith(groupsPath))).toHaveLength(0)
    expect(original).toEqual(team('general', 'general'))
  })

  it('keeps ordinary creation general even after opening the role creation path', async () => {
    apiFake.on('POST /api/v1/ai-groups', apiFake.ok(team('new-general', 'general')))
    const wrapper = await panel()
    await wrapper.get('.role-entry button').trigger('click'); await settle()
    ;(document.querySelector('.dialog-actions .ui-btn--secondary') as HTMLButtonElement).click(); await settle()
    await wrapper.get('.detail-actions button').trigger('click'); await settle()
    expect((document.querySelector('#ai-group-edit-type') as HTMLSelectElement).value).toBe('general')
    nameInput().value = 'Ordinary'
    nameInput().dispatchEvent(new Event('input', { bubbles: true })); await settle()
    primary().click(); await settle()
    expect(requestsOf('POST', groupsPath)[0].body).toEqual({ name: 'Ordinary', group_type: 'general', owner_scope: 'system' })
    expect(wrapper.get('.group-detail-head h2').text()).toBe('new-general')
    expect(wrapper.find('.role-matrix').exists()).toBe(false)
  })

  it.each([
    ['a network failure', () => networkError(), () => i18n.global.t('error.network')],
    ['a forbidden answer', () => httpError(403, { detail: 'forbidden' }), () => i18n.global.t('error.forbidden')],
    ['a name conflict', () => httpError(409, { error: { code: 'ai_group_name_conflict', message: 'name conflict' } }), () => i18n.global.t('gui.ai.errors.ai_group_name_conflict')],
  ])('keeps a failed creation visible without treating other errors as role conflicts: %s', async (label, reply, text) => {
    const clock = label === 'a network failure' ? fakeClock() : null
    apiFake.on('POST /api/v1/ai-groups', reply())
    const wrapper = await panel()
    await submitRole(wrapper)
    expect(document.querySelector('.form-error')?.textContent).toContain(text())
    expect(primary().disabled).toBe(false)
    expect(wrapper.find('.role-matrix').exists()).toBe(false)
    expect(wrapper.emitted('changed')).toBeUndefined()
    expect(listGets()).toHaveLength(0)
    if (clock) {
      await restoreConnection(clock)
      clock.restore()
    }
  })

  it('recovers an explicit duplicate from the server and opens the existing role', async () => {
    apiFake.on('POST /api/v1/ai-groups', httpError(409, { error: { code: 'ai_role_group_exists', message: 'role exists' } }))
    apiFake.on('GET /api/v1/ai-groups', apiFake.ok({ items: [team('general', 'general'), team('existing', 'role')] }))
    const wrapper = await panel()
    await submitRole(wrapper)
    expect(requestsOf('POST', groupsPath)).toHaveLength(1)
    await waitUntil(() => wrapper.get('.group-detail-head h2').text() === 'existing')
    expect(listGets()).toHaveLength(1)
    expect(wrapper.get('.group-detail-head h2').text()).toBe('existing')
    expect(wrapper.findAll('.role-matrix-row')).toHaveLength(1)
    expect(document.querySelector('.form-error')).toBeNull()
  })

  it.each(['failed', 'missing'])('retries only GET after duplicate recovery is %s', async (mode) => {
    apiFake.on('POST /api/v1/ai-groups', httpError(409, { error: { code: 'ai_role_group_exists', message: 'role exists' } }))
    const existing = team('existing', 'role')
    apiFake.on('GET /api/v1/ai-groups',
      mode === 'failed' ? httpError(500, { error: { code: 'lookup_failed', message: 'lookup offline' } }) : apiFake.ok({ items: [team('general', 'general')] }),
      apiFake.ok({ items: [team('general', 'general'), existing] }))
    const wrapper = await panel()
    await submitRole(wrapper)
    await waitUntil(() => wrapper.find('.role-entry[role="alert"]').exists())
    expect(wrapper.get('.role-entry[role="alert"]').text()).toContain(mode === 'failed' ? 'lookup offline' : '다시 조회')
    expect(wrapper.find('.role-matrix').exists()).toBe(false)
    // The normal dialog cannot offer another role POST while recovery is pending.
    await wrapper.get('.detail-actions button').trigger('click'); await settle()
    expect((document.querySelector('#ai-group-edit-type option[value="role"]') as HTMLOptionElement).disabled).toBe(true)
    ;(document.querySelector('.dialog-actions .ui-btn--secondary') as HTMLButtonElement).click(); await settle()
    await wrapper.get('.role-entry button').trigger('click')
    await waitUntil(() => wrapper.get('.group-detail-head h2').text() === 'existing')
    expect(requestsOf('POST', groupsPath)).toHaveLength(1)
    expect(listGets()).toHaveLength(2)
    expect(wrapper.get('.group-detail-head h2').text()).toBe('existing')
  })

  it('keeps a general selection made while duplicate recovery is loading', async () => {
    apiFake.on('POST /api/v1/ai-groups', httpError(409, { error: { code: 'ai_role_group_exists', message: 'role exists' } }))
    const lookup = apiFake.hold()
    apiFake.on('GET /api/v1/ai-groups', lookup.reply)
    const wrapper = await panel()
    await submitRole(wrapper)
    expect(wrapper.get('.role-entry[role="status"] button').attributes('disabled')).toBeDefined()
    await wrapper.get('.group-index-item').trigger('click'); await settle()
    lookup.release(apiFake.ok({ items: [team('general', 'general'), team('existing', 'role')] })); await settle()
    expect(wrapper.get('.group-detail-head h2').text()).toBe('general')
    expect(wrapper.find('.role-matrix').exists()).toBe(false)
  })

  it('adds a delayed created group without overriding a later general selection', async () => {
    const create = apiFake.hold()
    apiFake.on('POST /api/v1/ai-groups', create.reply)
    const wrapper = await panel()
    await submitRole(wrapper)
    await wrapper.get('.group-index-item').trigger('click'); await settle()
    create.release(apiFake.ok(team('new-role', 'role'))); await settle()
    expect(wrapper.findAll('.group-index-item')).toHaveLength(2)
    expect(wrapper.get('.group-detail-head h2').text()).toBe('general')
    await wrapper.setProps({ initialGroups: [team('general', 'general'), team('new-role', 'role')] }); await settle()
    expect(wrapper.get('.group-detail-head h2').text()).toBe('general')
    expect(wrapper.emitted('changed')).toHaveLength(1)
  })

  it('preserves explicit general selection through save and GET refresh', async () => {
    const refreshed = [{ ...team('general', 'general'), enabled: false }, team('roles', 'role')]
    apiFake.on('PUT /api/v1/ai-groups/:id/state', apiFake.ok(copy(refreshed[0])))
    apiFake.on('GET /api/v1/ai-groups', apiFake.ok({ items: copy(refreshed) }))
    const wrapper = await panel([team('general', 'general'), team('roles', 'role')])
    await wrapper.findAll('.group-index-item')[0].trigger('click'); await settle()
    await wrapper.get('.head-actions .ui-toggle').trigger('click'); await settle()
    await wrapper.setProps({ initialGroups: copy(refreshed) }); await settle()
    expect(wrapper.get('.group-detail-head h2').text()).toBe('general')
    expect(wrapper.findAll('.block')).toHaveLength(2)
    expect(wrapper.find('.role-matrix').exists()).toBe(false)
  })

  it.each([false, true])('offers non-administrators their own role group and group creation (empty=%s)', async (empty) => {
    setCurrentUserWithCaps({ username: 'reader', email: null, isAdmin: false })
    const wrapper = await panel(empty ? [] : [team('general', 'general')])
    expect(wrapper.get('.role-entry').text()).toContain('AI 역할 그룹이 없습니다.')
    expect(wrapper.get('.role-entry button').text()).toBe('AI 역할 그룹 만들기')
    expect(wrapper.find('.detail-actions button').exists()).toBe(true)
    expect(requestsOf('POST', groupsPath)).toHaveLength(0)
  })

  it('blocks a role submit if another role appears while the creation dialog is open', async () => {
    const wrapper = await panel()
    await wrapper.get('.role-entry button').trigger('click'); await settle()
    nameInput().value = 'Roles'
    nameInput().dispatchEvent(new Event('input', { bubbles: true })); await settle()
    await wrapper.setProps({ initialGroups: [team('general', 'general'), team('roles', 'role')] }); await settle()
    expect(primary().disabled).toBe(true)
    expect(requestsOf('POST', groupsPath)).toHaveLength(0)
  })
})

describe('the role entry while the group list loads', () => {
  beforeEach(() => {
    setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
    serveSeededUserRefresh()
    roleProfileServer(initialProfiles())
  })
  afterEach(() => setCurrentUserWithCaps(null))

  it('does not claim no role before GET completes, and retries a failed initial load', async () => {
    const first = apiFake.hold()
    apiFake.on('GET /api/v1/system/ai-providers', apiFake.ok({ providers: [] }))
    apiFake.on('GET /api/v1/me/ai-providers', apiFake.ok({ providers: [], default_provider_id: null, updated_at: null }))
    apiFake.on('GET /api/v1/ai-groups', first.reply, apiFake.ok({ items: [team('general', 'general'), team('roles', 'role')] }))
    const { wrapper } = await mountApp(AiSettingsView, { route: '/ai?tab=groups', routes: [{ path: '/ai', component: AiSettingsView }] })
    await settle()
    expect(wrapper.find('.view-loading').exists()).toBe(true)
    expect(wrapper.find('.role-entry').exists()).toBe(false)
    first.release(httpError(500, { error: { code: 'lookup_failed', message: 'initial groups offline' } }))
    await waitUntil(() => wrapper.find('.view-error').exists())
    expect(wrapper.get('.view-error').text()).toContain('initial groups offline')
    expect(wrapper.find('.role-entry').exists()).toBe(false)
    await wrapper.get('.view-error button').trigger('click')
    await waitUntil(() => wrapper.find('.role-matrix-row').exists())
    expect(listGets()).toHaveLength(2)
    expect(wrapper.get('.group-detail-head h2').text()).toBe('roles')
    expect(wrapper.findAll('.role-matrix-row')).toHaveLength(1)
    expect(requestsOf('POST', groupsPath)).toHaveLength(0)
  })
})

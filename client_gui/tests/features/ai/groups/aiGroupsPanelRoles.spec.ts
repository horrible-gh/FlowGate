import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { mountApp } from '@testkit/mount/mountApp'
import { copy, initialProfiles, roleProfileServer, team } from '@testkit/seed/features/ai/roleProfileServer'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import AiGroupsPanel from '@/features/ai/groups/AiGroupsPanel.vue'
import AiGroupEditDialog from '@/features/ai/groups/AiGroupEditDialog.vue'
import type { AiGroup } from '@/features/ai/types'

const listGets = (): RecordedRequest[] => apiFake.requests.filter((r) => r.method === 'GET' && r.path === '/api/v1/ai-groups')
const dialogPrimary = () => document.querySelector('.dialog-actions .ui-btn--primary') as HTMLButtonElement

async function groupsPanel(initialGroups: AiGroup[]) {
  const { wrapper } = await mountApp(AiGroupsPanel, { props: { providers: [], initialGroups } })
  await settle()
  return wrapper
}

describe('the AI groups panel with role groups', () => {
  beforeEach(() => {
    setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
    serveSeededUserRefresh()
    roleProfileServer(initialProfiles())
  })
  afterEach(() => setCurrentUserWithCaps(null))

  it('shows matrix only in role groups and preserves general group controls', async () => {
    const wrapper = await groupsPanel([team('roles', 'role'), team('general', 'general')])
    expect(wrapper.find('.role-matrix').exists()).toBe(true)
    expect(wrapper.find('.block').exists()).toBe(false)
    expect(wrapper.find('.head-actions').exists()).toBe(false)
    await wrapper.findAll('.group-index-item')[1].trigger('click'); await settle()
    expect(wrapper.find('.role-matrix').exists()).toBe(false)
    expect(wrapper.findAll('.block')).toHaveLength(2)
    expect(wrapper.find('.head-actions .ui-toggle').exists()).toBe(true)
  })

  it('locks group type in edit and omits hidden description/supervisor fields', async () => {
    const { wrapper } = await mountApp(AiGroupEditDialog, {
      props: { open: true, kind: 'group', initial: { name: 'Roles', group_type: 'role', description: 'keep' } },
    })
    await settle()
    expect((document.querySelector('#ai-group-edit-type') as HTMLSelectElement).disabled).toBe(true)
    expect(document.querySelector('#ai-group-edit-desc')).toBeNull()
    dialogPrimary().click(); await settle()
    expect(wrapper.emitted('save')?.[0]).toEqual([{ name: 'Roles', group_type: 'role' }])
  })

  it('disables role type when it already exists, and retains custom role description/criteria', async () => {
    const { wrapper } = await mountApp(AiGroupEditDialog, { props: { open: true, kind: 'group', roleGroupExists: true } })
    await settle()
    expect((document.querySelector('#ai-group-edit-type option[value="role"]') as HTMLOptionElement).disabled).toBe(true)
    await wrapper.setProps({ kind: 'role', initial: { name: 'Reviewer', description: 'checks', criteria: ['verification'] } }); await settle()
    expect(document.querySelector('#ai-group-edit-type')).toBeNull()
    expect((document.querySelector('#ai-group-edit-desc') as HTMLTextAreaElement).value).toBe('checks')
    dialogPrimary().click(); await settle()
    expect(wrapper.emitted('save')?.[0]).toEqual([{ name: 'Reviewer', description: 'checks', criteria: ['verification'] }])
  })

  it('emits changed after deleting the selected general group', async () => {
    apiFake.on('DELETE /api/v1/ai-groups/:id', apiFake.ok(undefined, 204))
    const wrapper = await groupsPanel([team('general', 'general'), team('roles', 'role')])
    await wrapper.findAll('.group-index-item')[0].trigger('click'); await settle()
    await wrapper.get('.head-actions .danger-icon').trigger('click'); await settle()
    ;(document.querySelector('.ui-confirm-actions .ui-btn--danger') as HTMLButtonElement).click(); await settle()
    expect(wrapper.emitted('changed')).toHaveLength(1)
    expect(wrapper.get('.group-detail-head h2').text()).toBe('roles')
  })

  it.each([false, true])('retains a completed OFF update after selecting another group (reload fails=%s)', async (reloadFails) => {
    const write = apiFake.hold()
    const refresh = apiFake.hold()
    apiFake.on('PUT /api/v1/ai-groups/:id/state', write.reply)
    apiFake.on('GET /api/v1/ai-groups', refresh.reply)
    const updated = { ...team('general', 'general'), enabled: false }
    const wrapper = await groupsPanel([team('general', 'general'), team('roles', 'role')])
    await wrapper.findAll('.group-index-item')[0].trigger('click'); await settle()
    await wrapper.get('.head-actions .ui-toggle').trigger('click')
    await wrapper.findAll('.group-index-item')[1].trigger('click'); await settle()
    // The write response must update A and notify its parent before the GET finishes.
    write.release(apiFake.ok(copy(updated))); await settle()
    expect(wrapper.findAll('.group-index-item')[0].classes()).toContain('off')
    expect(wrapper.findAll('.group-index-item')[0].get('.off-tag').text()).toBe('OFF')
    expect(wrapper.emitted('changed')).toHaveLength(1)
    expect(listGets()).toHaveLength(1)
    expect(wrapper.get('.group-detail-head h2').text()).toBe('roles')
    expect(wrapper.find('.role-matrix').exists()).toBe(true)
    if (reloadFails) refresh.release(httpError(500, { detail: 'refresh unavailable' }))
    else refresh.release(apiFake.ok({ items: [updated, team('roles', 'role')] }))
    await settle()
    expect(wrapper.findAll('.group-index-item')[0].classes()).toContain('off')
    expect(wrapper.get('.group-detail-head h2').text()).toBe('roles')
    expect(wrapper.find('.role-matrix').exists()).toBe(true)
    expect(wrapper.emitted('changed')).toHaveLength(1)
  })

  it.each(['write', 'refresh'])('refreshes default flags while preserving selection changed during %s', async (phase) => {
    const write = apiFake.hold()
    const refresh = apiFake.hold()
    apiFake.on('PUT /api/v1/ai-groups/:id/state', write.reply)
    apiFake.on('GET /api/v1/ai-groups', refresh.reply)
    const previous = { ...team('previous', 'general'), is_default: true }
    const updated = { ...team('general', 'general'), is_default: true }
    const wrapper = await groupsPanel([team('general', 'general'), previous, team('roles', 'role')])
    await wrapper.findAll('.group-index-item')[0].trigger('click')
    await wrapper.get('.head-actions button[title="기본팀으로"]').trigger('click')
    if (phase === 'write') await wrapper.findAll('.group-index-item')[1].trigger('click')
    write.release(apiFake.ok(copy(updated))); await settle()
    expect(wrapper.emitted('changed')).toHaveLength(1)
    expect(listGets()).toHaveLength(1)
    if (phase === 'refresh') await wrapper.findAll('.group-index-item')[1].trigger('click')
    refresh.release(apiFake.ok({ items: [updated, { ...previous, is_default: false }, team('roles', 'role')] })); await settle()
    expect(wrapper.findAll('.group-index-item')[0].find('.star').exists()).toBe(true)
    expect(wrapper.findAll('.group-index-item')[1].find('.star').exists()).toBe(false)
    expect(wrapper.get('.group-detail-head h2').text()).toBe('previous')
    expect(wrapper.find('.team-badge').exists()).toBe(false)
    expect(wrapper.find('.role-matrix').exists()).toBe(false)
  })
})

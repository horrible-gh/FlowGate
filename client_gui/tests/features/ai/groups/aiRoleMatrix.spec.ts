import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { mountApp } from '@testkit/mount/mountApp'
import { CHOICES, copy, initialProfiles, profile, readProfiles, roleProfileServer } from '@testkit/seed/features/ai/roleProfileServer'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { DEFAULT_PALETTE_ITEMS } from '@/features/palette/paletteCatalog'
import AiRoleMatrix from '@/features/ai/groups/AiRoleMatrix.vue'
import type { AiRoleProfiles } from '@/features/ai/types'

const writesOf = (method: string): RecordedRequest[] => apiFake.requests.filter((r) => r.method === method && r.path.includes('/role-profiles'))
const cellWrites = (): RecordedRequest[] => writesOf('PUT').filter((r) => r.path.includes('/roles/'))

async function matrix(id = 'roles', canEdit = true, locale: 'ko' | 'en' | 'ja' = 'ko') {
  const { wrapper } = await mountApp(AiRoleMatrix, { props: { groupId: id, canEdit }, locale })
  await settle()
  return wrapper
}

describe('the role matrix of a role group', () => {
  let saved: AiRoleProfiles

  beforeEach(() => {
    setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
    serveSeededUserRefresh()
    saved = roleProfileServer(initialProfiles())
  })
  afterEach(() => setCurrentUserWithCaps(null))

  it('starts with just common, updates inherited labels, and keeps not_used independent', async () => {
    const wrapper = await matrix()
    expect(wrapper.findAll('.role-matrix-row')).toHaveLength(1)
    expect(wrapper.find('.remove-kind').exists()).toBe(false)
    await wrapper.get('.add-kind-select').setValue('T'); await settle()
    expect(wrapper.get('[data-type="T"] [data-role="instruction"] option').text()).toBe('공용 · 미설정')
    await wrapper.get('[data-type="T"] [data-role="review"]').setValue('not_used'); await settle()
    await wrapper.get('[data-type="common"] [data-role="instruction"]').setValue('provider:p1'); await settle()
    expect(wrapper.get('[data-type="T"] [data-role="instruction"] option').text()).toBe('공용 · Model One')
    expect((wrapper.get('[data-type="T"] [data-role="instruction"]').element as HTMLSelectElement).value).toBe('inherit')
    expect((wrapper.get('[data-type="T"] [data-role="review"]').element as HTMLSelectElement).value).toBe('not_used')
    const writes = cellWrites()
    expect(writes[writes.length - 1].path).toBe('/api/v1/ai-groups/roles/role-profiles/common/roles/instruction')
    expect(writes[writes.length - 1].body).toEqual({ kind: 'assigned', provider_id: 'p1' })
  })

  it('excludes existing types, disables when all are added, and restores a removed candidate', async () => {
    const wrapper = await matrix()
    await wrapper.get('.add-kind-select').setValue('T'); await settle()
    expect(wrapper.find('.add-kind-select option[value="T"]').exists()).toBe(false)
    await wrapper.get('.add-kind-select').setValue('D'); await settle()
    expect(wrapper.get('.add-kind-select').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-type="T"] .remove-kind').trigger('click'); await settle()
    expect(wrapper.find('.add-kind-select option[value="T"]').exists()).toBe(true)
    expect(wrapper.get('.add-kind-select').attributes('disabled')).toBeUndefined()
  })

  it.each(['ko', 'ja', 'en'] as const)('uses the palette names and order without confirmation or other documents (%s)', async (language) => {
    const documentCards = DEFAULT_PALETTE_ITEMS.filter((item) => item.docType)
    apiFake.on('GET /api/v1/ai-groups/:id/role-profile-options', apiFake.ok({
      ...copy(CHOICES),
      types: [...documentCards].reverse().map((item) => ({ type_key: item.docType!, label: 'catalog label' }))
        .concat([{ type_key: 'R', label: 'Requirements' }, { type_key: 'confirm', label: 'Confirm' }, { type_key: 'TR', label: 'Report' }]),
    }))
    const wrapper = await matrix('roles', true, language)
    const offered = wrapper.findAll('.add-kind-select option').slice(1)
    expect(offered.map((option) => option.attributes('value'))).toEqual(documentCards.map((item) => item.docType))
    expect(offered.map((option) => option.text())).toEqual(documentCards.map((item) => i18n.global.t(`gui.designer.palette.items.${item.labelKey}`)))
    await wrapper.get('.add-kind-select').setValue('D'); await settle()
    expect(wrapper.get('[data-type="D"] .role-kind strong').text()).toBe(i18n.global.t('gui.designer.palette.items.basic_design'))
  })

  it('restores the last confirmed cell and keeps rows after failed add/delete', async () => {
    saved.items.push(profile('T'))
    apiFake.on('PUT /api/v1/ai-groups/:id/role-profiles/:key/roles/:role', httpError(500, { error: { code: 'write_failed', message: 'write refused' } }))
    apiFake.on('DELETE /api/v1/ai-groups/:id/role-profiles/:key', httpError(500, { error: { code: 'delete_failed', message: 'delete refused' } }))
    apiFake.on('PUT /api/v1/ai-groups/:id/role-profiles/:key', httpError(500, { error: { code: 'add_failed', message: 'add refused' } }))
    const wrapper = await matrix()
    await wrapper.get('[data-type="T"] [data-role="review"]').setValue('provider:p1'); await settle()
    expect((wrapper.get('[data-type="T"] [data-role="review"]').element as HTMLSelectElement).value).toBe('inherit')
    expect(wrapper.get('[role="alert"]').text()).toContain('write refused')
    await wrapper.get('[data-type="T"] .remove-kind').trigger('click'); await settle()
    expect(wrapper.find('[data-type="T"]').exists()).toBe(true)
    await wrapper.get('.add-kind-select').setValue('D'); await settle()
    expect(wrapper.find('[data-type="D"]').exists()).toBe(false)
  })

  it('distinguishes committed write/read failure and retries only GET', async () => {
    const wrapper = await matrix()
    // The confirmation read after the write fails once; the retry reads again.
    apiFake.on('GET /api/v1/ai-groups/:id/role-profiles', httpError(500, { error: { code: 'read_failed', message: 'read failed' } }), readProfiles(saved))
    await wrapper.get('[data-type="common"] [data-role="review"]').setValue('not_used'); await settle()
    expect(wrapper.get('[role="alert"]').text()).toContain('저장 확인 실패')
    expect((wrapper.get('[data-role="review"]').element as HTMLSelectElement).value).toBe('not_used')
    await wrapper.get('[role="alert"] button').trigger('click'); await settle()
    expect(cellWrites()).toHaveLength(1)
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })

  it('ignores a delayed read when the group changes', async () => {
    const pending = apiFake.hold()
    apiFake.on('GET /api/v1/ai-groups/:id/role-profiles', pending.reply, readProfiles(saved))
    const wrapper = await matrix('old')
    await wrapper.setProps({ groupId: 'new' }); await settle()
    pending.release(apiFake.ok({ ai_group_id: 'old', items: [profile('common'), profile('R')] })); await settle()
    expect(wrapper.find('[data-type="R"]').exists()).toBe(false)
    expect(apiFake.requests.some((r) => r.method === 'GET' && r.path === '/api/v1/ai-groups/new/role-profiles')).toBe(true)
  })

  it('serializes across unmount/remount and ignores a delayed write from the old screen epoch', async () => {
    const pending = apiFake.hold()
    apiFake.on('PUT /api/v1/ai-groups/:id/role-profiles/:key/roles/:role', pending.reply)
    const first = await matrix()
    await first.get('[data-type="common"] [data-role="review"]').setValue('not_used'); await settle()
    first.unmount()
    const second = await matrix()
    expect(writesOf('GET')).toHaveLength(1)
    saved.items[0].roles.review = { kind: 'not_used' }
    pending.release(apiFake.ok(copy(saved))); await settle()
    expect(writesOf('GET')).toHaveLength(2)
    expect((second.get('[data-role="review"]').element as HTMLSelectElement).value).toBe('not_used')
  })

  it('keeps saved unavailable references visible and does not offer them for new assignments', async () => {
    saved.items[0].roles.review = { kind: 'assigned', provider_id: 'deleted', provider_name: 'Old AI', is_available: false, status: 'broken' } as never
    const wrapper = await matrix()
    const selected = wrapper.get('[data-role="review"] option[value="provider:deleted"]')
    expect(selected.text()).toBe('Old AI (사용 불가)')
    expect(selected.attributes('disabled')).toBeDefined()
    expect((wrapper.get('[data-role="review"]').element as HTMLSelectElement).value).toBe('provider:deleted')
    await settle()
    expect(writesOf('PUT')).toHaveLength(0)
  })

  it('is read-only for a non-administrator', async () => {
    saved.items.push(profile('T'))
    const wrapper = await matrix('roles', false)
    expect(wrapper.findAll('select').every((select) => select.attributes('disabled') !== undefined)).toBe(true)
    expect(wrapper.find('.remove-kind').exists()).toBe(false)
  })
})

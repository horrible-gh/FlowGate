import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import AiProvidersPanel from '@/features/ai/providers/AiProvidersPanel.vue'
import type { ProviderItem } from '@/features/ai/types'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { cliPresetAnswers } from '@testkit/seed/features/ai/cliPresetAnswers'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const SYSTEM = '/api/v1/system/ai-settings'
const MINE = '/api/v1/me/ai-providers'
const cli = (id: string): ProviderItem => ({ id, name: id, exec_type: 'cli', kind: 'custom', enabled: true, cli_command: 'fake-cli' })
const confirmButton = () => document.querySelector('.ui-confirm-actions .ui-btn--danger') as HTMLButtonElement
const puts = (path: string): RecordedRequest[] => apiFake.requests.filter((request) => request.method === 'PUT' && request.path === path)

function listRoutes(system: ProviderItem[], mine: ProviderItem[] = []) {
  apiFake.on(`GET ${SYSTEM}`, apiFake.ok({ providers: system, default_provider_id: system[0]?.id ?? null, updated_at: null }))
  apiFake.on(`GET ${MINE}`, apiFake.ok({ providers: mine, default_provider_id: mine[0]?.id ?? null, updated_at: null }))
  apiFake.on('GET /api/v1/me/ai-order', apiFake.ok({ order: [] }))
}

async function panel() {
  const { wrapper } = await mountApp(AiProvidersPanel, {})
  await settle()
  return wrapper
}

beforeEach(() => {
  serveSeededUserRefresh()
  setCurrentUserWithCaps({ username: 'admin', email: null, isAdmin: true })
  cliPresetAnswers()
})
afterEach(() => {
  setCurrentUserWithCaps(null)
})

describe('provider list deletion', () => {
  it('removes a provider with completed history immediately and after reload', async () => {
    const items = [cli('past'), cli('keep')]
    listRoutes(items)
    apiFake.on(`PUT ${SYSTEM}`, apiFake.ok({ providers: [items[1]], default_provider_id: 'keep', updated_at: null }))
    const w = await panel()
    await w.find('.danger-icon').trigger('click')
    confirmButton().click()
    await settle()
    expect(w.findAll('.name-title-row b').map((n) => n.text())).toEqual(['keep'])
    w.unmount()
    apiFake.on(`GET ${SYSTEM}`, apiFake.ok({ providers: [items[1]], default_provider_id: 'keep', updated_at: null }))
    const reloaded = await panel()
    expect(reloaded.findAll('.name-title-row b').map((n) => n.text())).toEqual(['keep'])
  })
  it('keeps delete disabled during a pending save and does not lose an operation silently', async () => {
    const items = [cli('one'), cli('two')]
    listRoutes(items)
    const hold = apiFake.hold()
    apiFake.on(`PUT ${SYSTEM}`, hold.reply)
    const w = await panel()
    await w.find('.provider-card .ui-toggle').trigger('click')
    await settle()
    expect(w.find('.danger-icon').attributes('disabled')).toBeDefined()
    await w.find('.danger-icon').trigger('click')
    expect(document.querySelector('.ui-confirm-actions')).toBeNull()
    hold.release(apiFake.ok({ providers: [{ ...items[0], enabled: false }, items[1]], default_provider_id: 'one', updated_at: null }))
    await waitUntil(() => w.find('.danger-icon').attributes('disabled') === undefined)
    await w.find('.danger-icon').trigger('click')
    expect(document.querySelector('.ui-confirm-actions')).not.toBeNull()
    expect(puts(SYSTEM)).toHaveLength(1)
  })
  it('keeps the list, default and confirmation on failure, then adopts the server list on retry', async () => {
    const items = [cli('one'), cli('two')]
    listRoutes(items, [cli('mine')])
    apiFake.on(`PUT ${SYSTEM}`,
      httpError(409, { detail: { code: 'provider_in_use' } }),
      apiFake.ok({ providers: [items[1]], default_provider_id: 'two', updated_at: null }))
    const w = await panel()
    await w.find('.danger-icon').trigger('click')
    confirmButton().click()
    await settle()
    expect(w.findAll('.provider-card')).toHaveLength(3)
    expect(w.findAll('.provider-card')[0].find('.system-default').exists()).toBe(true)
    expect(document.querySelector('.ui-confirm-actions')).not.toBeNull()
    expect(document.body.textContent).toContain(String(i18n.global.t('common.toast.ai_provider_in_use')))
    confirmButton().click()
    await settle()
    expect(puts(SYSTEM)).toHaveLength(2)
    expect(puts(SYSTEM)[1].body).toEqual({ providers: [items[1]], default_provider_id: 'two' })
    expect(w.findAll('.name-title-row b').map((n) => n.text())).toEqual(['two', 'mine'])
    expect(document.querySelector('.ui-confirm-actions')).toBeNull()
  })
  it('holds the confirmation while saving and ignores a repeated confirm', async () => {
    const items = [cli('one')]
    listRoutes(items)
    const hold = apiFake.hold()
    apiFake.on(`PUT ${SYSTEM}`, hold.reply)
    const w = await panel()
    await w.find('.danger-icon').trigger('click')
    confirmButton().click()
    await settle()
    expect(confirmButton().disabled).toBe(true)
    expect((document.querySelector('.ui-confirm-actions .ui-btn--secondary') as HTMLButtonElement).disabled).toBe(true)
    // A repeated confirm click reaches the disabled button; the dialog ignores it while the save is busy.
    confirmButton().dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await settle()
    expect(puts(SYSTEM)).toHaveLength(1)
    expect(w.findAll('.provider-card')).toHaveLength(1)
    hold.release(apiFake.ok({ providers: [], default_provider_id: null, updated_at: null }))
    await waitUntil(() => w.findAll('.provider-card').length === 0)
    expect(document.querySelector('.ui-confirm-actions')).toBeNull()
  })
  it.each([19, 20, 21, 300])('deletes from %i items while search is active without dropping hidden rows or another owner', async (count) => {
    const items = Array.from({ length: count }, (_, i) => cli(`system-${i}`))
    const mine = [cli('mine')]
    listRoutes(items, mine)
    const target = items[Math.floor(count / 2)]
    const remaining = items.filter((p) => p.id !== target.id)
    apiFake.on(`PUT ${SYSTEM}`, apiFake.ok({ providers: remaining, default_provider_id: items[0].id, updated_at: null }))
    const w = await panel()
    expect(w.findAll('.provider-card')).toHaveLength(count + 1)
    await w.find('.detail-search input').setValue(target.id)
    // Names may share prefixes; select the exact card for the target.
    const card = w.findAll('.provider-card').find((c) => c.find('.name-title-row b').text() === target.name)!
    await card.find('.danger-icon').trigger('click')
    confirmButton().click()
    await settle()
    expect(puts(SYSTEM)).toHaveLength(1)
    expect(puts(SYSTEM)[0].body).toEqual({ providers: remaining, default_provider_id: items[0].id })
    expect(puts(MINE)).toHaveLength(0)
    await w.find('.detail-search input').setValue('')
    expect(w.findAll('.provider-card')).toHaveLength(count)
    expect(w.findAll('.name-title-row b').map((n) => n.text())).toContain('mine')
  })
  it('applies the 300 limit independently to both owners', async () => {
    const list = Array.from({ length: 300 }, (_, i) => cli(`item-${i}`))
    listRoutes(list, list.map((p) => ({ ...p, id: `my-${p.id}` })))
    const w = await panel()
    expect(w.find('.detail-actions button').attributes('disabled')).toBeDefined()
    expect(w.findAll('.provider-card')).toHaveLength(600)
  })
})

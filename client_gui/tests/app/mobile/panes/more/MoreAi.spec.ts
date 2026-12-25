import type { VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { useMobileContext } from '@/app/mobile/mobileContext'
import MoreAi from '@/app/mobile/panes/more/MoreAi.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { initialProfiles, roleProfileServer, team } from '@testkit/seed/features/ai/roleProfileServer'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { waitUntil } from '@testkit/time/waitUntil'

// More › AI management on a phone: the owner filter for everyone, wide tables as rows that open a detail, one level back at a time.

const ctx = useMobileContext()
const running = {
  evaluation_id: 'ev-1', lifecycle: 'running', can_cancel: true,
  target: { provider_id: 'p1', provider_name: 'Sonnet' }, judge: { provider_id: 'p1', provider_name: 'Sonnet' },
  task: { title: 'Task', summary: null }, total_score: null, final_score: null, human_review: null, evaluation_set: null,
  review_summary: null, scores: [], created_at: '2026-09-30T00:00:00Z',
}

beforeEach(() => {
  ctx.showTab('more')
  setCurrentUserWithCaps({ username: 'me', email: null, isAdmin: false })
  serveSeededUserRefresh()
  apiFake.on('GET /api/v1/system/ai-providers', apiFake.ok({ providers: [{ id: 'p1', name: 'Sonnet', exec_type: 'cli', kind: 'claude', enabled: true }], default_provider_id: 'p1' }))
  apiFake.on('GET /api/v1/me/ai-providers', apiFake.ok({ providers: [{ id: 'm1', name: 'Mine', exec_type: 'cli', kind: 'claude', enabled: true }], default_provider_id: null, updated_at: null }))
  apiFake.on('GET /api/v1/me/ai-order', apiFake.ok({ order: [] }))
  apiFake.on('GET /api/v1/ai-evaluations/:id', apiFake.ok(running))
  apiFake.on('GET /api/v1/ai-evaluations/groups', apiFake.ok({ items: [{ kind: 'adhoc', set: null, title: 'Task', latest_at: running.created_at, evaluations: [running] }], next_cursor: null }))
  apiFake.on('POST /api/v1/ai-evaluations/:id/cancel', apiFake.ok({ ...running, lifecycle: 'cancelled' }))
  apiFake.on('GET /api/v1/ai-groups', apiFake.ok({ items: [{ ...team('roles', 'role'), owner_scope: 'user', can_edit: true }] }))
  roleProfileServer(initialProfiles())
})

afterEach(() => {
  setCurrentUserWithCaps(null)
  ctx.showTab('home')
})

async function openPart(key: string, shown: string) {
  const { wrapper } = await mountApp(MoreAi, { route: '/' })
  await wrapper.get(`.mchips [data-tab="${key}"]`).trigger('click')
  await waitUntil(() => wrapper.find(shown).exists())
  return wrapper
}

const cards = (wrapper: VueWrapper) => wrapper.findAll('.provider-card .name-box b').map((name) => name.text())
const surface = (selector: string) => document.querySelector<HTMLElement>(`.ui-modal-surface ${selector}`)

describe('More › AI management', () => {
  it('splits the list into all, system AI and my AI for anyone, without reorder handles', async () => {
    const wrapper = await openPart('ai', '.provider-card')
    expect(cards(wrapper)).toEqual(['Sonnet', 'Mine'])
    const filter = wrapper.findAll('.segmented button')
    expect(filter.map((button) => button.text())).toEqual(['전체', '시스템 AI', '내 AI'])
    await filter[1].trigger('click')
    expect(cards(wrapper)).toEqual(['Sonnet'])
    await filter[2].trigger('click')
    expect(cards(wrapper)).toEqual(['Mine'])
    expect(wrapper.find('.grip').exists()).toBe(false)
  })

  it('opens an evaluation from its row and cancels it there', async () => {
    const wrapper = await openPart('evaluation', '.group-head')
    await wrapper.get('.group-head').trigger('click')
    expect(wrapper.find('.eval-row .action-btn--danger').exists()).toBe(false)
    await wrapper.get('.eval-row:not(.eval-row--head)').trigger('click')
    await waitUntil(() => surface('[data-test="evaluation-detail-cancel"]') !== null)
    surface('[data-test="evaluation-detail-cancel"]')!.click()
    await waitUntil(() => apiFake.sequence().includes('POST /api/v1/ai-evaluations/ev-1/cancel'))
    await waitUntil(() => surface('') === null)
  })

  it('opens a group as its own level and a role row as a window with its choices', async () => {
    const wrapper = await openPart('groups', '.group-index-item')
    expect(wrapper.find('.group-detail').exists()).toBe(false)
    await wrapper.get('.group-index-item').trigger('click')
    await waitUntil(() => wrapper.find('.mline[data-type="common"]').exists())
    expect(wrapper.get('h1').text()).toBe('roles')
    expect(wrapper.find('.mchips').exists()).toBe(false)
    expect(wrapper.find('.role-matrix-head').exists()).toBe(false)
    await wrapper.get('.mline[data-type="common"]').trigger('click')
    expect(document.querySelectorAll('.ui-modal-surface [data-test="role-detail"] select')).toHaveLength(4)
    await wrapper.get('.mhead-back').trigger('click')
    expect(wrapper.get('h1').text()).toBe('AI 관리')
    expect(wrapper.find('.group-index-item').exists()).toBe(true)
    await wrapper.get('.mhead-back').trigger('click')
    expect(wrapper.emitted('back')).toHaveLength(1)
  })
})

import { afterEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { mountApp } from '@testkit/mount/mountApp'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import AiProvidersPanel from '@/features/ai/providers/AiProvidersPanel.vue'
import type { ProviderItem } from '@/features/ai/types'

// System AI and my AI, local and remote, in ONE order of mine. Any card can go above any other; an administrator's
// change of the system AI's relative order is also the fallback order (linked).
const systemAi: ProviderItem[] = [
  { id: 'sys-local', name: 'System local', exec_type: 'cli', kind: 'claude', enabled: true, cli_command: 'claude -p', exec_location: 'local' },
  { id: 'sys-remote', name: 'System remote', exec_type: 'cli', kind: 'claude', enabled: true, exec_location: 'remote' },
]
const myAi: ProviderItem[] = [
  { id: 'my-remote', name: 'My agent', exec_type: 'cli', kind: 'claude', enabled: true, exec_location: 'remote', target_agent_id: 'agt' },
  { id: 'my-local', name: 'My local', exec_type: 'cli', kind: 'claude', enabled: true, exec_location: 'local' },
]

const names = (wrapper: VueWrapper) =>
  wrapper.findAll('.provider-card').map((card) => card.find('.name-title-row b').text())

/** Saves the order as sent; `changed` is what the server answers for the fallback order. */
const echoOrder = (changed = false) => (request: RecordedRequest) => apiFake.ok({
  order: (request.body as { order: string[] }).order, system_order_changed: changed,
})

async function mountPanel(order: string[] = [], admin = false) {
  serveSeededUserRefresh()
  setCurrentUserWithCaps({ username: admin ? 'admin' : 'member', email: null, isAdmin: admin })
  const system = admin
    ? apiFake.on('GET /api/v1/system/ai-settings', apiFake.ok({ providers: systemAi, default_provider_id: 'sys-local', updated_at: null }))
    : apiFake.on('GET /api/v1/system/ai-providers', apiFake.ok({ providers: systemAi, default_provider_id: 'sys-local' }))
  apiFake.on('GET /api/v1/me/ai-providers', apiFake.ok({ providers: myAi, default_provider_id: null, updated_at: null }))
  apiFake.on('GET /api/v1/me/ai-order', apiFake.ok({ order }))
  const { wrapper } = await mountApp(AiProvidersPanel)
  await settle()
  return { wrapper, system }
}

describe('the AI list in my own order', () => {
  afterEach(() => setCurrentUserWithCaps(null))

  it('shows my saved order, mixing owners and modes, with one rank sequence', async () => {
    const { wrapper } = await mountPanel(['my-remote', 'sys-remote', 'my-local', 'sys-local'])
    expect(names(wrapper)).toEqual(['My agent', 'System remote', 'My local', 'System local'])
    expect(wrapper.findAll('.provider-card .rank').map((r) => r.text())).toEqual(['1', '2', '3', '4'])
  })

  it('drops my remote agent AI above a system local AI', async () => {
    const save = apiFake.on('PUT /api/v1/me/ai-order', echoOrder())
    const { wrapper } = await mountPanel()
    const cards = wrapper.findAll('.provider-card')
    await cards[2].trigger('dragstart')
    await cards[0].trigger('dragover')
    await cards[0].trigger('drop')
    await settle()
    expect(save.requests[0].body).toEqual({ order: ['my-remote', 'sys-local', 'sys-remote', 'my-local'] })
    expect(names(wrapper)).toEqual(['My agent', 'System local', 'System remote', 'My local'])
  })

  // The owner filter is an administrator's only.
  it('an owner filter still moves within my whole order', async () => {
    const save = apiFake.on('PUT /api/v1/me/ai-order', echoOrder())
    const { wrapper } = await mountPanel(['sys-local', 'my-remote', 'sys-remote', 'my-local'], true)
    await wrapper.findAll('.segmented button')[2].trigger('click') // my AI only
    expect(names(wrapper)).toEqual(['My agent', 'My local'])
    await wrapper.findAll('button.grip')[1].trigger('keydown', { key: 'ArrowUp' })
    await settle()
    expect(save.requests[0].body).toEqual({ order: ['sys-local', 'my-local', 'my-remote', 'sys-remote'] })
  })

  it('a failed save puts the order back and says why', async () => {
    apiFake.on('PUT /api/v1/me/ai-order', httpError(500, { detail: 'AI 순서를 저장하지 못했습니다.' }))
    const { wrapper } = await mountPanel()
    await wrapper.findAll('button.grip')[3].trigger('keydown', { key: 'ArrowUp' })
    await settle()
    expect(names(wrapper)).toEqual(['System local', 'System remote', 'My agent', 'My local'])
    expect(document.body.textContent).toContain('AI 순서를 저장하지 못했습니다.')
  })

  it('an administrator is told when the fallback order moved with the drag, and the system list is read again', async () => {
    const save = apiFake.on('PUT /api/v1/me/ai-order', apiFake.ok({
      order: ['sys-remote', 'sys-local', 'my-remote', 'my-local'], system_order_changed: true,
    }))
    const { wrapper, system } = await mountPanel([], true)
    // The drag hint above the list is gone; the drag itself still saves the fallback order.
    expect(wrapper.find('[data-test="ai-order-hint"]').exists()).toBe(false)
    await wrapper.findAll('button.grip')[1].trigger('keydown', { key: 'ArrowUp' })
    await settle()
    expect(save.requests[0].body).toEqual({ order: ['sys-remote', 'sys-local', 'my-remote', 'my-local'] })
    expect(system.requests).toHaveLength(2)
    expect(document.body.textContent).toContain('시스템 폴백 순서도 함께 변경되었습니다.')
  })

  it('no notice when the fallback order did not change', async () => {
    apiFake.on('PUT /api/v1/me/ai-order', echoOrder(false))
    const { wrapper, system } = await mountPanel([], true)
    await wrapper.findAll('button.grip')[3].trigger('keydown', { key: 'ArrowUp' })
    await settle()
    expect(document.body.textContent).not.toContain('시스템 폴백 순서도 함께 변경되었습니다.')
    expect(system.requests).toHaveLength(1)
  })
})

import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import AiProvidersPanel from '@/features/ai/providers/AiProvidersPanel.vue'
import type { ProviderItem } from '@/features/ai/types'
import { serveSeededUserRefresh, setCurrentUserWithCaps as setCurrentUser } from '@testkit/seed/shared/permissions/capabilities'
import { apiFake } from '@testkit/network/apiFake'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

// On the AI management list someone who cannot change system AI is not shown the owner filter, a system AI's
// switch or lock, or a switched-off system AI. The administrator's list is unchanged.
const systemAi: ProviderItem[] = [
  { id: 'sys-a', name: 'System A', exec_type: 'cli', kind: 'claude', enabled: true, cli_command: 'claude -p', exec_location: 'local' },
  { id: 'sys-off', name: 'System off', exec_type: 'cli', kind: 'claude', enabled: false, exec_location: 'remote' },
  { id: 'sys-b', name: 'System B', exec_type: 'cli', kind: 'claude', enabled: true, exec_location: 'remote' },
]
const myAi: ProviderItem[] = [
  { id: 'my-a', name: 'My A', exec_type: 'cli', kind: 'claude', enabled: true, exec_location: 'local' },
]

type Panel = Awaited<ReturnType<typeof mountPanel>>
const names = (wrapper: Panel) => wrapper.findAll('.provider-card').map((card) => card.find('.name-title-row b').text())
const card = (wrapper: Panel, name: string) =>
  wrapper.findAll('.provider-card').find((c) => c.find('.name-title-row b').text() === name)!
const orderSaves = (): string[][] => apiFake.requests
  .filter((request) => request.method === 'PUT' && request.path === '/api/v1/me/ai-order')
  .map((request) => (request.body as { order: string[] }).order)
const echoOrder = () => apiFake.on('PUT /api/v1/me/ai-order',
  (request) => apiFake.ok({ order: (request.body as { order: string[] }).order, system_order_changed: false }))

async function mountPanel({
  admin = false,
  order = [] as string[],
  myDefault = null as string | null,
  systemDefault = 'sys-a' as string | null,
  system = systemAi,
} = {}) {
  serveSeededUserRefresh()
  setCurrentUser({ username: admin ? 'admin' : 'member', email: null, isAdmin: admin })
  if (admin) {
    apiFake.on('GET /api/v1/system/ai-settings', apiFake.ok({ providers: system, default_provider_id: systemDefault, updated_at: null }))
  } else {
    apiFake.on('GET /api/v1/system/ai-providers', apiFake.ok({ providers: system, default_provider_id: systemDefault }))
  }
  apiFake.on('GET /api/v1/me/ai-providers', apiFake.ok({ providers: myAi, default_provider_id: myDefault, updated_at: null }))
  apiFake.on('GET /api/v1/me/ai-order', apiFake.ok({ order }))
  const { wrapper } = await mountApp(AiProvidersPanel)
  await settle()
  return wrapper
}

describe('AI List for someone who cannot change system AI', () => {
  it('shows no owner filter, no switched-off system AI, and ranks the shown cards from 1', async () => {
    const wrapper = await mountPanel({ order: ['sys-a', 'sys-off', 'my-a', 'sys-b'] })
    expect(wrapper.find('.segmented').exists()).toBe(false)
    expect(names(wrapper)).toEqual(['System A', 'My A', 'System B'])
    expect(wrapper.findAll('.provider-card .rank').map((r) => r.text())).toEqual(['1', '2', '3'])
    expect(wrapper.findAll('.provider-card.is-off')).toHaveLength(0)
    expect(wrapper.get('.count-hint').text()).toBe(i18n.global.t('gui.ai.owned.count_split', { system: 2, mine: 1 }))
    wrapper.unmount()
  })

  it('shows no switch or lock on a system AI but keeps my default, pin and reorder there; my AI keeps its switch', async () => {
    const wrapper = await mountPanel()
    const sys = card(wrapper, 'System A')
    // The cell stays (columns line up) but holds nothing.
    expect(sys.get('.status-cell').element.childElementCount).toBe(0)
    expect(sys.find('.read-only-hint').exists()).toBe(false)
    expect(sys.find('button.radio').exists()).toBe(true)
    expect(sys.find('[data-test="ai-pin-toggle"]').exists()).toBe(true)
    expect(sys.find('button.grip').exists()).toBe(true)
    expect(wrapper.find('.read-only-hint').exists()).toBe(false)
    const mine = card(wrapper, 'My A')
    expect(mine.get('.status-cell').element.childElementCount).toBe(1)
    expect(mine.findAll('.row-actions button').length).toBeGreaterThan(0)
    wrapper.unmount()
  })

  it('picks a system AI as my default and pins it', async () => {
    apiFake.on('PUT /api/v1/me/ai-default', apiFake.ok({ default_provider_id: 'sys-b' }))
    const wrapper = await mountPanel()
    await card(wrapper, 'System B').get('button.radio').trigger('click')
    await settle()
    expect(apiFake.requests.filter((request) => request.method === 'PUT').map((request) => request.body))
      .toEqual([{ provider_id: 'sys-b' }])
    expect(card(wrapper, 'System B').get('button.radio').classes()).toContain('on')
    await card(wrapper, 'System B').get('[data-test="ai-pin-toggle"]').trigger('click')
    await settle()
    expect(card(wrapper, 'System B').get('[data-test="ai-pin-toggle"]').attributes('aria-pressed')).toBe('true')
    wrapper.unmount()
  })

  // Only the shown cards change places among the places they hold; the hidden "System off" keeps its index (1).
  it('keyboard ↑ on My A keeps the hidden system AI at its place in my whole order', async () => {
    echoOrder()
    const wrapper = await mountPanel({ order: ['sys-a', 'sys-off', 'my-a', 'sys-b'] })
    await wrapper.findAll('button.grip')[1].trigger('keydown', { key: 'ArrowUp' })
    await settle()
    expect(orderSaves()).toContainEqual(['my-a', 'sys-off', 'sys-a', 'sys-b'])
    expect(names(wrapper)).toEqual(['My A', 'System A', 'System B'])
    expect(wrapper.findAll('.provider-card .rank').map((r) => r.text())).toEqual(['1', '2', '3'])
    wrapper.unmount()
  })

  it('keyboard ↓ on System A keeps the hidden system AI at its place instead of moving it to the front', async () => {
    echoOrder()
    const wrapper = await mountPanel({ order: ['sys-a', 'sys-off', 'my-a', 'sys-b'] })
    await wrapper.findAll('button.grip')[0].trigger('keydown', { key: 'ArrowDown' })
    await settle()
    expect(orderSaves()).toContainEqual(['my-a', 'sys-off', 'sys-a', 'sys-b'])
    expect(names(wrapper)).toEqual(['My A', 'System A', 'System B'])
    wrapper.unmount()
  })

  it('dragging down past a hidden system AI keeps it at its place', async () => {
    echoOrder()
    const wrapper = await mountPanel({ order: ['sys-a', 'sys-off', 'my-a', 'sys-b'] })
    const cards = wrapper.findAll('.provider-card')
    await cards[0].trigger('dragstart')
    await cards[2].trigger('dragover')
    await cards[2].trigger('drop')
    await settle()
    expect(orderSaves()).toContainEqual(['my-a', 'sys-off', 'sys-b', 'sys-a'])
    expect(names(wrapper)).toEqual(['My A', 'System B', 'System A'])
    wrapper.unmount()
  })

  it('dragging up past a hidden system AI keeps it at its place', async () => {
    echoOrder()
    const wrapper = await mountPanel({ order: ['sys-a', 'sys-off', 'my-a', 'sys-b'] })
    const cards = wrapper.findAll('.provider-card')
    await cards[2].trigger('dragstart')
    await cards[0].trigger('dragover')
    await cards[0].trigger('drop')
    await settle()
    expect(orderSaves()).toContainEqual(['sys-b', 'sys-off', 'sys-a', 'my-a'])
    expect(names(wrapper)).toEqual(['System B', 'System A', 'My A'])
    wrapper.unmount()
  })

  it('a default that points at a switched-off system AI falls to the system default, so one card is marked', async () => {
    const wrapper = await mountPanel({ myDefault: 'sys-off' })
    const on = wrapper.findAll('.provider-card').filter((c) => c.get('button.radio').classes().includes('on'))
    expect(on.map((c) => c.find('.name-title-row b').text())).toEqual(['System A'])
    wrapper.unmount()
  })

  it('a switched-off system default falls to the first switched-on system AI', async () => {
    const wrapper = await mountPanel({ systemDefault: 'sys-off', order: ['my-a', 'sys-a', 'sys-off', 'sys-b'] })
    const on = wrapper.findAll('.provider-card').filter((c) => c.get('button.radio').classes().includes('on'))
    expect(on.map((c) => c.find('.name-title-row b').text())).toEqual(['System A'])
    wrapper.unmount()
  })

  it('with no system AI switched on, a default on a switched-off system AI falls to my first switched-on AI', async () => {
    const allOff = systemAi.map((p) => ({ ...p, enabled: false }))
    const wrapper = await mountPanel({ system: allOff, myDefault: 'sys-off', systemDefault: 'sys-a' })
    expect(names(wrapper)).toEqual(['My A'])
    const on = wrapper.findAll('.provider-card').filter((c) => c.get('button.radio').classes().includes('on'))
    expect(on.map((c) => c.find('.name-title-row b').text())).toEqual(['My A'])
    wrapper.unmount()
  })

  it('an administrator still sees the filter, every switch and the switched-off system AI', async () => {
    const wrapper = await mountPanel({ admin: true, order: ['sys-a', 'sys-off', 'my-a', 'sys-b'] })
    expect(wrapper.find('.segmented').exists()).toBe(true)
    expect(names(wrapper)).toEqual(['System A', 'System off', 'My A', 'System B'])
    expect(wrapper.findAll('.provider-card .rank').map((r) => r.text())).toEqual(['1', '2', '3', '4'])
    expect(card(wrapper, 'System off').classes()).toContain('is-off')
    expect(wrapper.findAllComponents({ name: 'Toggle' })).toHaveLength(4)
    expect(wrapper.get('.count-hint').text()).toBe(i18n.global.t('gui.ai.owned.count_split', { system: 3, mine: 1 }))
    wrapper.unmount()
  })
})

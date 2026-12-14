import { afterEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import i18n from '@shared/i18n'
import { apiFake } from '@testkit/network/apiFake'
import { cliPresetAnswers } from '@testkit/seed/features/ai/cliPresetAnswers'
import { settle } from '@testkit/time/settle'
import { mountApp } from '@testkit/mount/mountApp'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import AiProvidersPanel from '@/features/ai/providers/AiProvidersPanel.vue'
import type { ProviderItem } from '@/features/ai/types'

// The Designer's "내 AI" window (mine-only): my own AI and nothing else, for an administrator too.
const systemAi: ProviderItem[] = [
  { id: 'sys-local', name: 'System local', exec_type: 'cli', kind: 'claude', enabled: true, cli_command: 'claude -p', exec_location: 'local' },
  { id: 'sys-remote', name: 'System remote', exec_type: 'cli', kind: 'claude', enabled: true, exec_location: 'remote' },
]
const myAi: ProviderItem[] = [
  { id: 'my-remote', name: 'My agent', exec_type: 'cli', kind: 'claude', enabled: true, exec_location: 'remote', target_agent_id: 'agt' },
  { id: 'my-local', name: 'My local', exec_type: 'cli', kind: 'claude', enabled: true, exec_location: 'local' },
]

const names = (wrapper: VueWrapper) => wrapper.findAll('.provider-card').map((card) => card.find('.name-title-row b').text())

async function mountPanel({ order = [] as string[], admin = false, mine = myAi } = {}) {
  setCurrentUserWithCaps({ username: admin ? 'admin' : 'member', email: null, isAdmin: admin })
  serveSeededUserRefresh()
  cliPresetAnswers()
  if (admin) apiFake.on('GET /api/v1/system/ai-settings', apiFake.ok({ providers: systemAi, default_provider_id: 'sys-local', updated_at: null }))
  else apiFake.on('GET /api/v1/system/ai-providers', apiFake.ok({ providers: systemAi, default_provider_id: 'sys-local' }))
  apiFake.on('GET /api/v1/me/ai-providers', apiFake.ok({ providers: mine, default_provider_id: null, updated_at: null }))
  apiFake.on('GET /api/v1/me/ai-order', apiFake.ok({ order }))
  const { wrapper } = await mountApp(AiProvidersPanel, { props: { mineOnly: true } })
  await settle()
  return wrapper
}

describe('the my-AI window list (mine-only)', () => {
  afterEach(() => setCurrentUserWithCaps(null))

  it('shows only my AI in my order, numbered among themselves, with no owner filter', async () => {
    const wrapper = await mountPanel({ order: ['sys-local', 'my-local', 'sys-remote', 'my-remote'] })
    expect(names(wrapper)).toEqual(['My local', 'My agent'])
    expect(wrapper.findAll('.provider-card .rank').map((r) => r.text())).toEqual(['1', '2'])
    expect(wrapper.find('.segmented').exists()).toBe(false)
    expect(wrapper.get('.count-hint').text()).not.toContain('시스템')
  })

  it('hides system AI from an administrator too and shows no order hint', async () => {
    const wrapper = await mountPanel({ admin: true })
    expect(names(wrapper)).toEqual(['My agent', 'My local'])
    expect(wrapper.find('.mode-icon.owner.system').exists()).toBe(false)
    expect(wrapper.find('[data-test="ai-order-hint"]').exists()).toBe(false)
  })

  it('says so when I have no AI of my own, instead of showing system AI', async () => {
    const wrapper = await mountPanel({ mine: [] })
    expect(wrapper.findAll('.provider-card')).toHaveLength(0)
    expect(wrapper.get('.empty-row').text()).toBe(i18n.global.t('gui.ai.owned.empty_mine'))
  })

  it('moving my AI keeps the system AI where they are in my whole order', async () => {
    const save = apiFake.on('PUT /api/v1/me/ai-order', (request) => apiFake.ok({
      order: (request.body as { order: string[] }).order, system_order_changed: false,
    }))
    const wrapper = await mountPanel({ order: ['sys-local', 'my-remote', 'sys-remote', 'my-local'] })
    await wrapper.findAll('button.grip')[1].trigger('keydown', { key: 'ArrowUp' })
    await settle()
    expect(save.requests[0].body).toEqual({ order: ['sys-local', 'my-local', 'my-remote', 'sys-remote'] })
    expect(names(wrapper)).toEqual(['My local', 'My agent'])
  })

  it('an administrator adding from here can only add my AI', async () => {
    const wrapper = await mountPanel({ admin: true })
    await wrapper.get('.detail-actions button').trigger('click'); await settle()
    expect(document.querySelector('.ui-modal-surface')).not.toBeNull()
    // Only my list may be chosen, so the owner choice is not offered.
    expect(document.querySelector(`[role="radiogroup"][aria-label="${i18n.global.t('gui.ai.owned.field_owner')}"]`)).toBeNull()
  })
})

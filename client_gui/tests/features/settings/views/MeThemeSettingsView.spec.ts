import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import MeThemeSettingsView from '@/features/settings/views/MeThemeSettingsView.vue'
import { modelessStyle } from '@/core/overlay/modelessRegistry'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const READ = 'GET /api/v1/me/ui-settings'
const WRITE = 'PATCH /api/v1/me/ui-settings'
const stored = (style: string) => apiFake.ok({ settings: { designer_taskbar_style: style } })
const echo = (request: RecordedRequest) => apiFake.ok({ settings: { ...(request.body as object) } })
const styleOf = (request: RecordedRequest) => (request.body as Record<string, string>).designer_taskbar_style

const cards = (w: VueWrapper) => w.findAll('[data-test="taskbar-style-card"]')
const checked = (w: VueWrapper) => cards(w).filter(c => c.attributes('aria-checked') === 'true').map(c => c.attributes('data-style'))

async function view(): Promise<VueWrapper> {
  const { wrapper } = await mountApp(MeThemeSettingsView, {
    route: '/',
    stubs: { SettingsShell: { template: '<div><slot /></div>' }, SettingsSubnav: true, SettingsIcon: true },
  })
  return wrapper
}

async function loadedView(): Promise<VueWrapper> {
  const w = await view()
  await waitUntil(() => cards(w).length > 0)
  return w
}

beforeEach(() => {
  modelessStyle.value = 'flowgate'
  apiFake.on(READ, stored('future'))
})

describe('personal taskbar style', () => {
  it('shows one preview card per implemented style, with no dropdown, save button or saved wording', async () => {
    const w = await loadedView()
    expect(w.find('select').exists()).toBe(false)
    expect(w.get('[role="radiogroup"]').attributes('aria-label')).toBe(String(i18n.global.t('gui.taskbar.style')))
    expect(cards(w).map(c => c.text().replace('✓', '').trim())).toEqual(['FlowGate', 'Modern', 'Dock', 'Classic'])
    expect(cards(w).every(c => c.find('.pv').exists())).toBe(true)
    // An unknown stored value falls back to FlowGate.
    expect(checked(w)).toEqual(['flowgate'])
    expect(w.findAll('button').filter(b => !b.attributes('data-test'))).toHaveLength(0)
    expect(w.find('[role="status"]').exists()).toBe(false)
  })

  it('applies a pressed card at once and saves only the style, without any wording', async () => {
    const write = apiFake.on(WRITE, echo)
    const w = await loadedView()
    await w.get('[data-style="dock"]').trigger('click')
    expect(modelessStyle.value).toBe('dock')
    expect(checked(w)).toEqual(['dock'])
    await settle()
    expect(write.requests.map(r => r.body)).toEqual([{ designer_taskbar_style: 'dock' }])
    expect(w.find('[role="status"]').exists()).toBe(false)
    expect(w.find('[role="alert"]').exists()).toBe(false)
    // Pressing the card that is already chosen sends nothing.
    await w.get('[data-style="dock"]').trigger('click')
    await settle()
    expect(write.requests).toHaveLength(1)
  })

  it('writes only the last of several quick choices, in order', async () => {
    // The first save is still on its way while the next two cards are pressed.
    const first = apiFake.hold()
    const write = apiFake.on(WRITE, first.reply, echo)
    const w = await loadedView()
    await w.get('[data-style="modern"]').trigger('click')
    await w.get('[data-style="dock"]').trigger('click')
    await w.get('[data-style="classic"]').trigger('click')
    await settle()
    expect(write.requests).toHaveLength(1)
    expect(checked(w)).toEqual(['classic'])
    // The late answer for the first choice does not take the screen back to it.
    first.release(stored('modern'))
    await waitUntil(() => expect(write.requests).toHaveLength(2))
    await settle()
    expect(write.requests.map(styleOf)).toEqual(['modern', 'classic'])
    expect(modelessStyle.value).toBe('classic')
    expect(checked(w)).toEqual(['classic'])
  })

  it('moves between the cards with the arrow keys, applying each one', async () => {
    apiFake.on(WRITE, echo)
    const w = await loadedView()
    const group = w.get('[role="radiogroup"]')
    await group.trigger('keydown', { key: 'ArrowRight' })
    await settle()
    expect(checked(w)).toEqual(['modern'])
    expect(document.activeElement?.getAttribute('data-style')).toBe('modern')
    expect(w.get('[data-style="modern"]').attributes('tabindex')).toBe('0')
    expect(w.get('[data-style="flowgate"]').attributes('tabindex')).toBe('-1')
    await group.trigger('keydown', { key: 'ArrowLeft' })
    await settle()
    await group.trigger('keydown', { key: 'ArrowLeft' })
    await settle()
    expect(checked(w)).toEqual(['classic'])
    expect(modelessStyle.value).toBe('classic')
  })

  it('puts the saved style back and says so only when the save fails, then permits retry', async () => {
    apiFake.on(WRITE, serverError(), echo)
    const w = await loadedView()
    await w.get('[data-style="classic"]').trigger('click')
    await waitUntil(() => w.find('[role="alert"]').exists())
    expect(w.get('[role="alert"]').text()).toBeTruthy()
    expect(checked(w)).toEqual(['flowgate'])
    expect(modelessStyle.value).toBe('flowgate')
    await w.get('[data-style="classic"]').trigger('click')
    await waitUntil(() => checked(w).join() === 'classic')
    expect(w.find('[role="alert"]').exists()).toBe(false)
    expect(checked(w)).toEqual(['classic'])
  })

  it('shows a failed read and retries before permitting a choice', async () => {
    apiFake.on(READ, serverError(), stored('future'))
    const write = apiFake.on(WRITE, echo)
    const w = await view()
    await waitUntil(() => w.find('[role="alert"]').exists())
    expect(cards(w)).toHaveLength(0)
    await w.get('button').trigger('click')
    await waitUntil(() => cards(w).length === 4)
    expect(cards(w)).toHaveLength(4)
    expect(write.requests).toHaveLength(0)
  })
})

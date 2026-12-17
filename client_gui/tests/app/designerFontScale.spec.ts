import { beforeAll, beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { apiFake } from '@testkit/network/apiFake'
import { openShellAt, startShellSession, waitForDesignerShell } from '@testkit/seed/app/shellEntryMount'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const TASKBAR = '[data-test="designer-taskbar"]'
const FONT_TAB = '[data-test="preferences-window"] [data-test="preferences-tab"][data-tab="font"]'
const ALL_ROW = '[data-test="preferences-window"] [data-test="font-scale-row"][data-area="all"]'
const inPage = (selector: string) => document.querySelector<HTMLElement>(selector)
// jsdom keeps a `zoom` style under its -webkit- name.
const shellZoom = (wrapper: VueWrapper): string => {
  const style = (wrapper.get('[data-test="designer-shell"]').element as HTMLElement).style
  return style.getPropertyValue('zoom') || style.getPropertyValue('-webkit-zoom')
}
const fontSaves = () => apiFake.requests
  .filter((request) => request.method === 'PATCH' && request.path === '/api/v1/me/ui-settings')
  .map((request) => request.body as Record<string, unknown>)
  .filter((body) => Object.keys(body ?? {}).some((field) => field.startsWith('designer_font_scale_')))

async function openDesigner(): Promise<VueWrapper> {
  const { wrapper } = await openShellAt('/designer', { designer: true })
  const [{ loadCurrentUser }] = await Promise.all([import('@/core/auth/currentUser'), import('@/features/settings')])
  await loadCurrentUser()
  await waitForDesignerShell(wrapper)
  return wrapper
}

async function openFontTab(wrapper: VueWrapper): Promise<void> {
  await wrapper.get(`${TASKBAR} .menu-trigger`).trigger('click')
  await settle(3)
  await wrapper.get(`${TASKBAR} [data-card="preferences"]`).trigger('click')
  await waitUntil(() => inPage(FONT_TAB) !== null)
  inPage(FONT_TAB)!.click()
  await waitUntil(() => inPage(ALL_ROW) !== null)
}

beforeAll(async () => {
  await Promise.all([import('@/app/App.vue'), import('@/app/router/index'), import('@/features/designer'), import('@/features/settings')])
})

beforeEach(() => {
  startShellSession()
  apiFake.on('GET /api/v1/me/ui-settings', apiFake.ok({ settings: { designer_font_scale_all: 120 } }))
  apiFake.on('PATCH /api/v1/me/ui-settings', (request) => apiFake.ok({ ok: true, settings: request.body }))
})

describe('the Designer font size in the real App', () => {
  it('applies the saved overall size to the Designer when it opens', async () => {
    const wrapper = await openDesigner()
    await waitUntil(() => shellZoom(wrapper) === '1.2')
    expect(shellZoom(wrapper)).toBe('1.2')
    expect(fontSaves()).toEqual([])
  })

  it('shows a Preferences change on the Designer at once and saves it', async () => {
    const wrapper = await openDesigner()
    await waitUntil(() => shellZoom(wrapper) === '1.2')
    await openFontTab(wrapper)
    await waitUntil(() => inPage(`${ALL_ROW} [data-test="font-scale-value"]`)?.textContent?.includes('120') === true)
    inPage(`${ALL_ROW} [data-test="font-scale-increase"]`)!.click()
    await settle(3)
    expect(shellZoom(wrapper)).toBe('1.35')
    await waitUntil(() => fontSaves().length === 1)
    expect(fontSaves()).toEqual([{ designer_font_scale_all: 135 }])
  })
})

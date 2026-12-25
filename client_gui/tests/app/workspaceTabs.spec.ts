import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { loadRouteLocation } from 'vue-router'
import { isPaneSwitch } from '@/core/overlay/panes'
import { expectAppChrome, openShellAt, startShellSession, waitForDesignerShell } from '@testkit/seed/app/shellEntryMount'
import { signedIn } from '@testkit/network/signedIn'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const SHELL = '[data-test="designer-shell"]'
const TAB = '[data-test="taskbar-tab"]'
const tabs = (wrapper: VueWrapper) => wrapper.findAll(TAB).map((tab) => `${tab.attributes('data-tab')}${tab.attributes('aria-pressed') === 'true' ? '*' : ''}`)
const pane = (wrapper: VueWrapper, key: string) => wrapper.get(`[data-test="workspace-pane"][data-pane="${key}"]`)

beforeAll(async () => {
  await Promise.all([import('@/app/App.vue'), import('@/app/router/index'), import('@/features/designer'), import('@/features/settings')])
})

beforeEach(() => { startShellSession() })

async function openDesigner() {
  const opened = await openShellAt('/designer', { designer: true })
  await waitForDesignerShell(opened.wrapper)
  await waitUntil(() => opened.wrapper.find(TAB).exists())
  return opened
}

describe('the workspace in the real App', () => {
  it('keeps the Designer mounted under another tab, switches, closes and ends on the dashboard', async () => {
    const { wrapper, router } = await openDesigner()
    const shell = wrapper.get(SHELL).element
    expect(tabs(wrapper)).toEqual(['designer*'])

    await router.push('/ai')
    await settle(3)
    expect(tabs(wrapper)).toEqual(['designer', 'ai*'])
    expect(wrapper.get(SHELL).element).toBe(shell)
    expect(pane(wrapper, 'designer').attributes('inert')).toBeDefined()
    expect(pane(wrapper, 'ai').attributes('inert')).toBeUndefined()
    expect(wrapper.find('header.gui-topbar').exists()).toBe(false)
    // what an open edit of the Designer knows a press on a tab by
    for (const tab of wrapper.findAll(TAB)) expect(isPaneSwitch(tab.element)).toBe(true)

    await wrapper.get(`${TAB}[data-tab="designer"]`).trigger('click')
    await waitUntil(() => router.currentRoute.value.path === '/designer')
    expect(wrapper.get(SHELL).element).toBe(shell)
    expect(pane(wrapper, 'designer').attributes('inert')).toBeUndefined()
    expect(pane(wrapper, 'ai').element.childElementCount).toBeGreaterThan(0)

    await wrapper.get(`${TAB}[data-tab="ai"]`).trigger('click')
    await waitUntil(() => router.currentRoute.value.path === '/ai')
    await wrapper.get('[data-test="taskbar-tab-close"][data-tab="ai"]').trigger('click')
    await waitUntil(() => wrapper.findAll(TAB).length === 1)
    expect(router.currentRoute.value.path).toBe('/designer')

    await router.push('/')
    await settle(3)
    expect(wrapper.find(SHELL).exists()).toBe(false)
    expectAppChrome(wrapper)
  })

  it('opens the tabs from the menu, and a window of the menu over the Designer', async () => {
    const { wrapper, router } = await openDesigner()
    // as main.ts does before it mounts: the Project screen asks who is signed in
    await (await import('@/core/auth/currentUser')).loadCurrentUser()
    // the screens are loaded on demand; the waits below count turns, not the time a module takes
    for (const path of ['/settings/project', '/ai', '/settings']) await loadRouteLocation(router.resolve(path))
    const press = async (key: string) => {
      await wrapper.get('[data-test="designer-taskbar"] .menu-trigger').trigger('click')
      await wrapper.get(`[data-test="designer-taskbar"] [data-card="${key}"]`).trigger('click')
    }
    for (const [key, path] of [['project', '/settings/project'], ['ai', '/ai'], ['settings', '/settings'], ['designer', '/designer']] as const) {
      await press(key)
      await waitUntil(() => { expect(router.currentRoute.value.path).toBe(path) })
    }
    expect(tabs(wrapper)).toEqual(['designer*', 'project', 'ai', 'settings'])

    await press('settings')
    await waitUntil(() => router.currentRoute.value.path === '/settings')
    await press('theme')
    await waitUntil(() => document.querySelector('[data-test="me-theme-window"]'))
    expect(tabs(wrapper)).toEqual(['designer*', 'project', 'ai', 'settings'])
  })

  it('opens the project window from the menu for a person who may not see the project screens', async () => {
    signedIn({ admin: false })
    const { wrapper, router } = await openDesigner()
    await (await import('@/core/auth/currentUser')).loadCurrentUser()
    await wrapper.get('[data-test="designer-taskbar"] .menu-trigger').trigger('click')
    await wrapper.get('[data-test="designer-taskbar"] [data-card="project"]').trigger('click')
    await waitUntil(() => document.querySelector('[data-test="project-window"]') !== null)
    expect(router.currentRoute.value.path).toBe('/designer')
    expect(tabs(wrapper)).toEqual(['designer*'])
  })

  it('leaves the address bar alone when AI management changes its inner tab in the background', async () => {
    const { wrapper, router } = await openDesigner()
    await router.push('/ai')
    await settle(3)
    await wrapper.get(`${TAB}[data-tab="designer"]`).trigger('click')
    await waitUntil(() => router.currentRoute.value.path === '/designer')
    await pane(wrapper, 'ai').get('[data-test="ai-manage"] [role="tab"][data-tab="other"]').trigger('click')
    await waitUntil(() => pane(wrapper, 'ai').get('[data-test="ai-manage"]').attributes('data-tab') === 'other')
    await settle(3)
    expect(router.currentRoute.value.fullPath).toBe('/designer')

    await wrapper.get(`${TAB}[data-tab="ai"]`).trigger('click')
    await waitUntil(() => router.currentRoute.value.fullPath === '/ai?tab=other')
    expect(pane(wrapper, 'ai').get('[data-test="ai-manage"]').attributes('data-tab')).toBe('other')
  })

  it('brings back the Designer and the viewed tab after a refresh', async () => {
    await openShellAt('/', { designer: true })
    const start = async () => {
      const [{ default: router }, { default: App }, { default: i18n }, { loadCurrentUser }] = await Promise.all([
        import('@/app/router/index'), import('@/app/App.vue'), import('@shared/i18n'), import('@/core/auth/currentUser'),
      ])
      await loadCurrentUser()
      return { router, mountApp: () => mount(App, { global: { plugins: [i18n, router, createPinia()] }, attachTo: document.body }) }
    }
    const first = await start()
    await first.router.push('/designer')
    await first.router.push('/ai')
    await first.router.push('/settings/me/account')
    await first.router.push('/ai')

    vi.resetModules()
    const again = await start()
    await again.router.push('/ai')
    const wrapper = again.mountApp()
    await waitForDesignerShell(wrapper)
    await waitUntil(() => wrapper.findAll(TAB).length > 0)
    expect(tabs(wrapper)).toEqual(['designer', 'ai*'])
  })
})

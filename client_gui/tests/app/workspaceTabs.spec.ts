import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { loadRouteLocation } from 'vue-router'
import { isPaneSwitch } from '@/core/overlay/panes'
import { pointerFake } from '@testkit/browser/pointerFake'
import { expectAppChrome, openShellAt, startShellSession, waitForDesignerShell } from '@testkit/seed/app/shellEntryMount'
import { apiFake } from '@testkit/network/apiFake'
import { signedIn } from '@testkit/network/signedIn'
import { historyOf, MERGE, serveStation } from '@testkit/seed/features/git/stationScreen'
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

const body = <T extends HTMLElement>(id: string) => document.querySelector<T>(`[data-testid="${id}"]`)

/** The Designer with the Agent screen in the Settings tab, where the name of a new Agent is typed and not saved. */
async function typeAgentName() {
  apiFake.on('GET /api/v1/me/agents', apiFake.ok({ agents: [] }))
  const { wrapper, router } = await openDesigner()
  await (await import('@/core/auth/currentUser')).loadCurrentUser()
  await loadRouteLocation(router.resolve('/settings/me/agents'))
  await router.push('/settings/me/agents')
  const pressTab = (key: string) => wrapper.get(`${TAB}[data-tab="${key}"]`).trigger('click')
  const mark = () => wrapper.find(`${TAB}[data-tab="settings"] .tab-dirty`).exists()
  await waitUntil(() => body<HTMLButtonElement>('agent-new')?.disabled === false)
  expect(mark()).toBe(false)
  body('agent-new')!.click()
  await waitUntil(() => body('agent-name'))
  const name = body<HTMLInputElement>('agent-name')!
  name.value = 'build-pc'
  name.dispatchEvent(new Event('input'))
  await waitUntil(mark)
  return { wrapper, router, pressTab, mark }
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

  it('shows the Git station in its tab or in the small window, never in both, and keeps what is picked and the chosen base', async () => {
    serveStation({ merges: [MERGE] })
    apiFake.on('GET /api/v1/projects/:id/git/history', ({ query }) => apiFake.ok({
      ...historyOf(), base: { branch: String(query.base ?? 'main'), tip: 'm2' }, base_choices: ['main', 'held'],
    }))
    const { wrapper, router } = await openDesigner()
    // loaded on demand; the waits below count turns, not the time a module takes
    await import('@/app/workspace/GitStationScreen.vue')
    const open = async () => {
      await wrapper.get('[data-test="designer-taskbar"] .menu-trigger').trigger('click')
      return wrapper.get('[data-test="designer-taskbar"] [data-card="git"]')
    }
    expect((await open()).attributes('aria-disabled')).toBe('true')
    await wrapper.get('[data-test="designer-taskbar"] .menu-trigger').trigger('click')

    const { useProjectStore } = await import('@/features/project')
    useProjectStore().restoreCurrentProject('p')
    await settle(3)
    await (await open()).trigger('click')
    const picked = () => [...document.querySelectorAll('.branch-row.is-picked')].map((row) => row.getAttribute('data-branch'))
    const inWindow = () => document.querySelector('.ui-modeless-panel [data-test="git-station"]') !== null
    await waitUntil(() => picked()[0] === 'main')
    expect([tabs(wrapper), inWindow()]).toEqual([['designer', 'git*'], false])
    expect(wrapper.get(`${TAB}[data-tab="git"] .tab-count`).text()).toBe('1')
    const base = () => document.querySelector('button .station-base-text')?.textContent
    await waitUntil(() => base() === 'main')
    await wrapper.get('[data-test="station-base-pick"]').trigger('click')
    await wrapper.get('[data-popup="base"] [data-base="held"]').trigger('click')
    await waitUntil(() => base() === 'held')
    await wrapper.get('[data-branch="feat/topic"] .branch-pick').trigger('click')

    await wrapper.get('[data-test="station-to-window"]').trigger('click')
    await waitUntil(() => inWindow() && picked().length === 1 && base())
    expect(base()).toBe('held')
    expect([tabs(wrapper), picked(), router.currentRoute.value.path]).toEqual([['designer*'], ['feat/topic'], '/designer'])

    document.querySelector<HTMLElement>('[data-test="station-to-tab"]')!.click()
    await waitUntil(() => tabs(wrapper).length === 2 && !inWindow() && picked().length === 1 && base())
    expect(base()).toBe('held')
    expect([tabs(wrapper), picked(), inWindow()]).toEqual([['designer', 'git*'], ['feat/topic'], false])
  })

  it('keeps the unsaved input of the Agent screen over a tab change, marks its tab, and asks before × and before the Designer closes', async () => {
    const { wrapper, router, pressTab, mark } = await typeAgentName()
    const pressClose = () => wrapper.get('[data-test="taskbar-tab-close"][data-tab="settings"]').trigger('click')

    await pressTab('designer')
    await waitUntil(() => router.currentRoute.value.path === '/designer')
    expect([body('leave-confirm'), mark()]).toEqual([null, true])

    // × from another tab: its own screen is shown and asks; staying keeps the input
    await pressClose()
    await waitUntil(() => body('leave-confirm'))
    expect(tabs(wrapper)).toEqual(['designer', 'settings*'])
    body('leave-stay')!.click()
    await waitUntil(() => !body('leave-confirm'))
    expect(body<HTMLInputElement>('agent-name')!.value).toBe('build-pc')

    // the Designer is closed from its own tab: asked as well, and discarding ends the workspace
    await pressTab('designer')
    await waitUntil(() => router.currentRoute.value.path === '/designer')
    void router.push('/')
    await waitUntil(() => body('leave-confirm'))
    expect(tabs(wrapper)).toEqual(['designer', 'settings*'])
    body('leave-discard')!.click()
    await waitUntil(() => router.currentRoute.value.path === '/')
    await settle(3)
    expectAppChrome(wrapper)
  })

  it('asks before the mobile screen of a touch device takes the unsaved input away', async () => {
    pointerFake('touch')
    localStorage.setItem('fg_device_view', 'desktop')
    const { wrapper, router, pressTab } = await typeAgentName()
    const pressMobile = () => wrapper.get('[data-test="designer-taskbar"] > [data-test="view-mobile"]').trigger('click')

    // with the edit window open: staying keeps the PC screen and the input
    await pressMobile()
    await waitUntil(() => body('leave-confirm'))
    expect(document.documentElement.dataset.device).toBe('desktop')
    body('leave-stay')!.click()
    await waitUntil(() => !body('leave-confirm'))
    await settle(3)
    expect([tabs(wrapper), localStorage.getItem('fg_device_view')]).toEqual([['designer', 'settings*'], 'desktop'])
    expect(body<HTMLInputElement>('agent-name')!.value).toBe('build-pc')

    // from another tab: the Settings tab is shown and asks; discarding goes to the mobile screen
    await pressTab('designer')
    await waitUntil(() => router.currentRoute.value.path === '/designer')
    await pressMobile()
    await waitUntil(() => body('leave-confirm'))
    expect(tabs(wrapper)).toEqual(['designer', 'settings*'])
    body('leave-discard')!.click()
    await waitUntil(() => document.documentElement.dataset.device !== 'desktop')
    await settle(3)
    expect([router.currentRoute.value.path, wrapper.find('[data-test="workspace"]').exists(), body('agent-name')]).toEqual(['/designer', false, null])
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

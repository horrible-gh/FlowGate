import { beforeEach, describe, expect, it } from 'vitest'
import { isNavigationFailure, NavigationFailureType } from 'vue-router'
import {
  expectAppChrome,
  openShellAt,
  startShellSession,
  visitLoggedOut,
} from '@testkit/seed/app/shellEntryMount'

beforeEach(() => {
  startShellSession()
})

describe('the app chrome around the routed screens', () => {
  it.each([
    ['/projects', 'projects'],
    ['/git', 'git'],
  ])('%s is still the placeholder screen with the Topbar and Sidebar', async (url, key) => {
    const { wrapper } = await openShellAt(url)

    expect(wrapper.get('.gui-coming-soon').attributes('data-nav-key')).toBe(key)
    expect(wrapper.find('[data-test="designer-shell"]').exists()).toBe(false)
    expectAppChrome(wrapper)
  })

  it('shows the settings hub, not a placeholder, with the Topbar and Sidebar at /settings', async () => {
    const { wrapper } = await openShellAt('/settings')

    expect(wrapper.find('.settings-hub').exists()).toBe(true)
    expect(wrapper.find('.gui-coming-soon').exists()).toBe(false)
    expect(wrapper.find('[data-test="designer-shell"]').exists()).toBe(false)
    expectAppChrome(wrapper)
  })

  it('leaves /ai and an unknown path as they were, each with the Topbar and Sidebar', async () => {
    const ai = await openShellAt('/ai')
    expect(ai.wrapper.find('.ai-settings-view').exists()).toBe(true)
    expectAppChrome(ai.wrapper)
    ai.wrapper.unmount()

    const missing = await openShellAt('/designerx')
    expect(missing.router.currentRoute.value.name).toBe('not-found')
    expect(missing.wrapper.find('[data-test="designer-shell"]').exists()).toBe(false)
    expectAppChrome(missing.wrapper)
  })

  it('keeps the Topbar and Sidebar on the Dashboard', async () => {
    const { wrapper } = await openShellAt('/')

    expect(wrapper.find('.dash').exists()).toBe(true)
    expectAppChrome(wrapper)
  })

  it('marks only the designer route as full-screen', async () => {
    const { default: router } = await import('@/app/router/index')

    const fullscreen = router.getRoutes().filter((route) => route.meta.fullscreen === true).map((route) => route.name)

    expect(fullscreen).toEqual(['designer'])
  })

  it('sends a logged-out /designer visit to the sign-in page with the app address as next before the Shell renders', async () => {
    const { failure, navigations, origin } = await visitLoggedOut('/designer')

    expect(isNavigationFailure(failure, NavigationFailureType.aborted)).toBe(true)
    expect(navigations).toEqual([{ kind: 'href', url: `${origin}/login?next=${encodeURIComponent('/app/designer')}` }])  })
})

import { describe, expect, it } from 'vitest'
import type { RouteRecordRaw } from 'vue-router'
import App from '@/app/App.vue'
import { PLACEHOLDER_NAV_KEYS } from '@/app/navigation'
import ComingSoonView from '@/app/views/ComingSoonView.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'

// The same placeholder routes the app router builds from the navigation list, in memory so the shell can be mounted.
const placeholderRoutes: RouteRecordRaw[] = PLACEHOLDER_NAV_KEYS.map((key) => ({
  path: `/${key}/:rest(.*)*`,
  name: key,
  component: ComingSoonView,
  meta: { navKey: key },
}))

describe('App shell topbar', () => {
  it('renders the Topbar alongside the matched route', async () => {
    // The project dialog the shell mounts asks for the workspace permissions once.
    apiFake.on('GET /api/v1/workspaces', apiFake.ok({ workspaces: [] }))

    const { wrapper, router } = await mountApp(App, { route: '/projects', routes: placeholderRoutes })
    await settle()

    expect(router!.currentRoute.value.name).toBe('projects')
    expect(wrapper.find('.app-header.gui-topbar').exists()).toBe(true)
    // The earlier GUI generation is gone, so there is no switch back to it.
    expect(wrapper.find('.gui-switch-btn').exists()).toBe(false)
    // The routed placeholder renders inside the shell's content area, and the shell root is not the shared sidebar grid.
    expect(wrapper.find('.gui-route-content .gui-coming-soon').exists()).toBe(true)
    expect(wrapper.find('.gui-app-shell').exists()).toBe(true)
    expect(wrapper.find('.app-shell').exists()).toBe(false)
  })
})

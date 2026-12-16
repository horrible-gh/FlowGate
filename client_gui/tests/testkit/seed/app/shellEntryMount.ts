// Opens the real App with the real /app router at an address, the way the browser does, and the checks of the two shell shapes.
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { expect, vi } from 'vitest'
import type { Router } from 'vue-router'
import { locationFake, type Navigation } from '@testkit/browser/locationFake'
import { apiFake } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { waitUntil } from '@testkit/time/waitUntil'

export interface OpenedShell {
  wrapper: VueWrapper
  router: Router
}

/**
 * Sign a person in and answer every other request with "not found". Replies a test registers after this call win,
 * so a spec calls it first in `beforeEach`.
 */
export function startShellSession(): void {
  apiFake.on('* /*', notFound())
  signedIn()
}

/**
 * Mount the real App on the real router, as a browser opening `/app<url>` does. Modules are loaded again for every
 * call because the router reads the address once, when it is created. `designer: true` loads the Designer first, so a
 * click that moves there does not wait for the module to be built.
 */
export async function openShellAt(url: string, options: { designer?: boolean } = {}): Promise<OpenedShell> {
  window.history.replaceState({}, '', `/app${url}`)
  vi.resetModules()
  const [{ default: router }, { default: App }, { default: i18n }, { registerAppMessages }] = await Promise.all([
    import('@/app/router/index'),
    import('@/app/App.vue'),
    import('@shared/i18n'),
    import('@/app/i18n'),
  ])
  if (options.designer) await import('@/features/designer')
  registerAppMessages(i18n)
  i18n.global.locale.value = 'ko'
  await router.push(url)
  const wrapper = mount(App, { global: { plugins: [i18n, router, createPinia()] }, attachTo: document.body })
  await router.isReady()
  return { wrapper, router }
}

/** Wait until a move to the Designer (which loads its module on demand) has drawn the Shell. */
export async function waitForDesignerShell(wrapper: VueWrapper): Promise<void> {
  await waitUntil(() => wrapper.find('[data-test="designer-shell"]').exists())
}

/** The Designer is a full-screen workspace: the Shell is shown and the App draws no Topbar and no Sidebar. */
export function expectDesignerShell(wrapper: VueWrapper): void {
  expect(wrapper.find('.gui-route-content [data-test="designer-shell"]').exists()).toBe(true)
  expect(wrapper.find('.gui-coming-soon').exists()).toBe(false)
  expect(wrapper.find('header.gui-topbar').exists()).toBe(false)
  expect(wrapper.find('aside.gui-sidebar').exists()).toBe(false)
  expect(wrapper.get('.gui-app-shell').classes()).toContain('is-fullscreen')
}

/** Every other screen keeps the Topbar and the Sidebar. */
export function expectAppChrome(wrapper: VueWrapper): void {
  expect(wrapper.find('header.gui-topbar').exists()).toBe(true)
  expect(wrapper.find('aside.gui-sidebar').exists()).toBe(true)
  expect(wrapper.get('.gui-app-shell').classes()).not.toContain('is-fullscreen')
}

export interface LoggedOutVisit {
  /** What `router.push` returned: a navigation failure when the guard stopped the move. */
  failure: unknown
  /** The moves of the page the guard asked for; nothing really navigates. */
  navigations: Navigation[]
  /** The origin the moves are resolved against. */
  origin: string
}

/** Open `/app<path>` with no session: the router's guard has to send the page to the sign-in address. */
export async function visitLoggedOut(path: string): Promise<LoggedOutVisit> {
  // The shared beforeEach signs in the other tests. This entry must actually have no session.
  delete window.__accessToken__
  sessionStorage.removeItem('fg_access_token')
  sessionStorage.removeItem('fg_refresh_token')
  localStorage.removeItem('fg_refresh_token')
  apiFake.on('* /*', notFound())
  window.history.replaceState({}, '', `/app${path}`)
  vi.resetModules()
  const { default: router } = await import('@/app/router/index')
  const origin = window.location.origin
  // The router has read the address by now; from here the guard sees the in-memory location.
  const { navigations } = locationFake(`${origin}/app${path}`)
  const failure = await router.push(path)
  return { failure, navigations, origin }
}

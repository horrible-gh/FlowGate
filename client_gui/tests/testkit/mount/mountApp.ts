import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory, createRouter, type RouteRecordRaw, type Router } from 'vue-router'
import type { Component } from 'vue'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'

export interface MountAppOptions {
  props?: Record<string, unknown>
  slots?: Record<string, unknown>
  attrs?: Record<string, unknown>
  /** Start path of an in-memory router. Giving `route` or `routes` installs the router. */
  route?: string
  /** Routes of the in-memory router; the default is one route that matches everything and renders nothing. */
  routes?: RouteRecordRaw[]
  /** Children replaced by stand-ins: component name -> `true` (an empty stand-in) or a component. See `commonStubs`. */
  stubs?: Record<string, unknown>
  /** The language of the screen texts. Default `ko`, which the screens' texts were written for. */
  locale?: 'ko' | 'en' | 'ja'
  /** Values for `inject`. */
  provide?: Record<string | symbol, unknown>
}

export interface MountedApp {
  wrapper: VueWrapper
  pinia: Pinia
  router: Router | null
}

let messagesRegistered = false

/**
 * Mount a component the way the app does: the app's own texts, a fresh Pinia store, and attached to the document.
 * The wrapper is unmounted after the test by setup/browserState.
 */
export async function mountApp(component: Component, options: MountAppOptions = {}): Promise<MountedApp> {
  if (!messagesRegistered) {
    registerAppMessages(i18n)
    messagesRegistered = true
  }
  i18n.global.locale.value = options.locale ?? 'ko'
  const pinia = createPinia()
  setActivePinia(pinia)
  const plugins: unknown[] = [pinia, i18n]
  let router: Router | null = null
  if (options.route !== undefined || options.routes) {
    router = createRouter({
      history: createMemoryHistory(),
      routes: options.routes ?? [{ path: '/:pathMatch(.*)*', component: { render: () => null } }],
    })
    await router.push(options.route ?? '/')
    await router.isReady()
    plugins.push(router)
  }
  const host = document.createElement('div')
  document.body.appendChild(host)
  const wrapper = mount(component as never, {
    props: options.props,
    slots: options.slots as never,
    attrs: options.attrs,
    attachTo: host,
    global: { plugins: plugins as never[], stubs: options.stubs as never, provide: options.provide as never },
  })
  return { wrapper: wrapper as unknown as VueWrapper, pinia, router }
}

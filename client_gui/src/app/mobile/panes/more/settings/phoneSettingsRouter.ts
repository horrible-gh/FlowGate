import { createMemoryHistory, createRouter, type RouteRecordRaw, type Router } from 'vue-router'
import { installSettingsAccessGuard, SettingsLayout } from '@/features/settings/routing'
import { settingsRoute } from '../../../../router/settingsRoutes'

// The phone's settings have a router of their own: the phone's address stays at `/`, and the settings screens open each
// other by address (links, `?team=`, the unsaved-changes guard). It holds the same screens under the same names and
// addresses as the app's table, and the same access rule, except that
// - the overview is the phone's own (PhoneSettingsHub.vue), and a scope is a list of its screens (PhoneSettingsScope.vue);
// - 「내 카드 관리」 and 「환경설정」, windows on the PC, are screens here;
// - the project area opens More › Projects instead (`onProject`), whose screens belong to that part.

export const PHONE_SCOPE_ROUTE = 'phone-settings-scope'
export const PHONE_CARDS_ROUTE = 'phone-settings-cards'
export const PHONE_PREFERENCES_ROUTE = 'phone-settings-preferences'

export const PHONE_HUB_PATH = '/settings'
export const PHONE_CARDS_PATH = '/settings/me/cards'
export const PHONE_PREFERENCES_PATH = '/settings/me/preferences'
export const phoneScopePath = (scope: string): string => `/settings/scope/${scope}`

const PHONE_ROUTES: RouteRecordRaw[] = [
  { path: '', name: 'settings', component: () => import('./PhoneSettingsHub.vue') },
  { path: 'scope/:scope(me|manage|system)', name: PHONE_SCOPE_ROUTE, component: () => import('./PhoneSettingsScope.vue'), props: true },
  { path: 'me/cards', name: PHONE_CARDS_ROUTE, component: () => import('./PhoneCardManage.vue') },
  { path: 'me/preferences', name: PHONE_PREFERENCES_ROUTE, component: () => import('./PhonePreferences.vue') },
  // Never drawn: `onProject` answers the move. Its name keeps the project scope in the settings menu.
  { path: 'project/:rest(.*)*', name: 'settings-project', component: { render: () => null } },
]

export function createPhoneSettingsRouter(onProject: () => void): Router {
  const shared = (settingsRoute.children ?? []).filter((route) => route.name !== 'settings' && route.path !== 'project')
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/settings', component: SettingsLayout, children: [...PHONE_ROUTES, ...shared] },
      { path: '/:rest(.*)*', redirect: PHONE_HUB_PATH },
    ],
  })
  installSettingsAccessGuard(router)
  router.beforeEach((to) => {
    if (to.name !== 'settings-project') return true
    onProject()
    return false
  })
  return router
}

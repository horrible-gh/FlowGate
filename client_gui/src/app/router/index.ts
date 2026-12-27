import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'
import { useDevice } from '@/core/device'
import { installAuthGuard } from '@/core/router/guard'
import { AiSettingsView } from '@/features/ai'
import { installSettingsAccessGuard } from '@/features/settings/routing'
import DashboardView from '../dashboard/DashboardView.vue'
import { PLACEHOLDER_NAV_KEYS } from '../navigation'
import ComingSoonView from '../views/ComingSoonView.vue'
import NotFoundView from '../views/NotFoundView.vue'
import { designerTaskbar } from '../workspace/designerParts'
import { installWorkspace } from '../workspace/workspace'
import { settingsRoute } from './settingsRoutes'

// app is the Dashboard; /app/projects and /git are honest
// "준비 중" placeholders. Each placeholder also owns everything below it (`/projects/...`),
// so a deep link keeps its section highlighted in the Sidebar.
// /app/ai is implemented by AiSettingsView, including System AI / My AI
//. /app/designer (and everything below it) is the Designer
// Shell; sub-paths are not interpreted yet, they keep the same Shell.
// `meta.fullscreen` makes App.vue drop its Topbar / Sidebar for the Designer.
// While the Designer is open these same routes are shown as tabs beside it (app/workspace).
//
// Nothing outside /settings redirects: a `redirect` rewrites the URL bar, and the earlier implementation contract
// is that an authenticated deep link (e.g. `/app/projects?tab=x`) and a browser refresh keep
// exactly the URL that was requested. Unknown paths render NotFoundView in place for the same
// reason.
const placeholderRoutes: RouteRecordRaw[] = PLACEHOLDER_NAV_KEYS.map((key) => ({
  path: `/${key}/:rest(.*)*`,
  name: key,
  component: ComingSoonView,
  meta: { navKey: key },
}))

const routes: RouteRecordRaw[] = [
  { path: '/', name: 'dashboard', component: DashboardView, meta: { navKey: 'dashboard' } },
  { path: '/ai/:rest(.*)*', name: 'ai', component: AiSettingsView, meta: { navKey: 'ai' } },
  { path: '/designer/:rest(.*)*', name: 'designer', component: () => import('@/features/designer').then((m) => { designerTaskbar.value = m.DesignerTaskbar; return m.DesignerShell }), meta: { navKey: 'designer', fullscreen: true } },
  settingsRoute,
  ...placeholderRoutes,
  { path: '/:pathMatch(.*)*', name: 'not-found', component: NotFoundView },
]

const router = createRouter({
  history: createWebHistory('/app'),
  routes,
})

installAuthGuard(router)
installSettingsAccessGuard(router)

// the mobile screen never loads the Designer (its route component would be fetched by the navigation itself).
router.beforeEach((to) => (to.name === 'designer' && !useDevice().isDesktop.value ? { path: '/', replace: true } : true))

// After the guards above: the tabs follow the address that is really shown.
installWorkspace(router)

export default router

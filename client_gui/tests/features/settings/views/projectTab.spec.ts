import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import { loadRouteLocation, RouterView, useRoute } from 'vue-router'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import router from '@/app/router/index'
import { providePane } from '@/core/overlay/panes'
import { useProjectStore } from '@/features/project'
import { waitUntil } from '@testkit/time/waitUntil'
import { resetSettingsAccess } from '@/features/settings/capabilities'
import { signIn } from '@testkit/seed/features/settings/settingsReplies'
import { resetProjectState, seedProjectSettingsAccess, serveProjects } from '@testkit/seed/features/settings/projectReplies'

// The project screens in the workspace's Project tab: the projects as a list, and "Open in Designer".

registerAppMessages(i18n)

// Like the workspace, the tab draws its own screens only: a move to the Designer is seen in the address, not here.
const Tab = defineComponent({
  setup() {
    providePane('project')
    const route = useRoute()
    return () => (route.path.startsWith('/settings') ? h(RouterView) : null)
  },
})

async function open(url: string, inDesigner: string | null = null) {
  const pinia = createPinia()
  const store = useProjectStore(pinia)
  if (inDesigner) store.activateProject(inDesigner)
  window.history.replaceState({}, '', `/app${url}`)
  await router.replace(url)
  const w = mount(Tab, { global: { plugins: [pinia, i18n, router], stubs: { teleport: true } } })
  await flushPromises()
  await waitUntil(() => w.find('[data-project]').exists())
  return { w, store }
}

const waitForPath = (target: string) => waitUntil(() => router.currentRoute.value.path === target)
const listed = (w: VueWrapper) => w.findAll('[data-project]').map((item) => item.attributes('data-project'))

beforeAll(async () => { await loadRouteLocation(router.resolve('/designer')) }, 60_000) // loaded on demand; its load time is not the tests' time

beforeEach(async () => {
  i18n.global.locale.value = 'ko'
  sessionStorage.clear()
  signIn('token-project-tab')
  resetProjectState()
  serveProjects(true)
  await seedProjectSettingsAccess({ username: 'admin', email: null, isAdmin: true })
  window.history.replaceState({}, '', '/app/')
  await router.replace('/')
})

describe('the Project tab', () => {
  it('opens on the project of the Designer, with the projects in place of the settings navigation', async () => {
    const { w } = await open('/settings/project', 'p3')
    await waitForPath('/settings/project/p3/general')
    await waitUntil(() => w.find('[data-panel="project-general"]').exists())
    expect(w.find('[data-scope]').exists()).toBe(false)
    expect(w.get('[data-project="p3"]').attributes('aria-current')).toBe('true')
    expect(w.findAll('[data-subnav]').map((item) => item.attributes('data-subnav'))).toEqual(['general', 'paths', 'git', 'members'])
  })

  it('reads the capabilities itself when no settings menu has read them yet', async () => {
    resetSettingsAccess()
    const { w } = await open('/settings/project', 'p3')
    await waitForPath('/settings/project/p3/general')
    await waitUntil(() => w.findAll('[data-subnav]').length === 4)
    expect(w.findAll('[data-subnav]').map((item) => item.attributes('data-subnav'))).toEqual(['general', 'paths', 'git', 'members'])
  })

  it('starts with no project when the Designer has none; finds by name and lists the inactive ones on request', async () => {
    const { w } = await open('/settings/project')
    expect(router.currentRoute.value.path).toBe('/settings/project')
    expect(listed(w)).toEqual(['p1', 'p3'])
    await w.get('[data-testid="project-include-inactive"]').setValue(true)
    expect(listed(w)).toEqual(['p1', 'p2', 'p3'])
    await w.get('[data-testid="project-tab-search"]').setValue('brav')
    expect(listed(w)).toEqual(['p2'])

    await w.get('[data-project="p2"]').trigger('click')
    await waitForPath('/settings/project/p2/general')
    await flushPromises()
    expect(w.get('[data-testid="project-open-designer"]').attributes('disabled')).toBeDefined()
  })

  // Which project the Designer then shows depends on its Flow tabs: tests/app/openInDesigner.spec.ts, on the real Designer.
  it('adds the project to the open ones, asks for its selection and goes to the Designer', async () => {
    const { w, store } = await open('/settings/project/p3/git', 'p1')
    expect(router.currentRoute.value.path).toBe('/settings/project/p3/git') // an address with a project wins
    await w.get('[data-testid="project-open-designer"]').trigger('click')
    await waitForPath('/designer')
    expect(store.openProjectIds).toEqual(['p1', 'p3'])
    expect(store.explicitOpenProjectId).toBe('p3')
  })
})

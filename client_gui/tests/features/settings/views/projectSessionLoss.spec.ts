import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import { RouterView } from 'vue-router'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import router from '@/app/router/index'
import { SESSION_CHECK_MS } from '@/features/settings/components/useLiveRequests'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { apiFake } from '@testkit/network/apiFake'
import { fakeClock } from '@testkit/time/fakeClock'
import { waitUntil } from '@testkit/time/waitUntil'
import { callLog, signIn } from '@testkit/seed/features/settings/settingsReplies'
import { GIT, LIST, ROOT, projectFixtures, projectState, resetProjectState, SETTINGS, serveProjects } from '@testkit/seed/features/settings/projectReplies'

// The project screens while the person's standing changes under them: a project removed by a reload, a failed
// reload, the administrator role taken away, and the periodic session check. Retry and refresh only re-read what
// is shown.

registerAppMessages(i18n)

const Host = defineComponent({ render: () => h(RouterView) })
const ADMIN = { username: 'admin', email: 'admin@flowgate.local', isAdmin: true }

let mark = 0
const requests = (): string[] => callLog().slice(mark).filter((call) => !call.startsWith('GET /api/v1/projects?status=active') && call !== 'GET /auth/me' && !call.startsWith('GET /api/v1/me/capabilities') && call !== 'GET /api/v1/workspaces')

async function open(url: string): Promise<VueWrapper> {
  window.history.replaceState({}, '', `/app${url}`)
  mark = apiFake.requests.length
  await router.replace(url)
  const w = mount(Host, { global: { plugins: [i18n, router], stubs: { teleport: true } } })
  await flushPromises()
  return w
}

const waitForPath = (target: string) => waitUntil(() => router.currentRoute.value.path === target)
const waitFor = (w: VueWrapper, selector: string) => waitUntil(() => w.find(selector).exists())
const text = (w: VueWrapper, testid: string) => w.get(`[data-testid="${testid}"]`).text().replace(/\s+/g, ' ').trim()
const options = (w: VueWrapper) => w.findAll('[data-testid="project-select"] option').map((o) => o.attributes('value'))

beforeEach(async () => {
  i18n.global.locale.value = 'ko'
  sessionStorage.clear()
  signIn('token-projects-session')
  resetProjectState()
  serveProjects()
  setCurrentUserWithCaps(ADMIN)
  serveSeededUserRefresh()
  window.history.replaceState({}, '', '/app/')
  await router.replace('/')
})

describe('project screens while the standing changes', () => {
  it('the selected project removed on reload: selection and section cleared, with a notice', async () => {
    const w = await open('/settings/project/p1/paths')
    await waitFor(w, '[data-testid="root-effective"]')
    projectState.projects = projectFixtures().filter((p) => (p as { project_id: string }).project_id !== 'p1')
    await w.get('[data-testid="projects-refresh"]').trigger('click')
    await waitForPath('/settings/project')
    expect(router.currentRoute.value.fullPath).toBe('/settings/project')
    expect(text(w, 'project-removed')).toContain('p1')
    expect(w.find('[data-panel="project-paths"]').exists()).toBe(false)
    expect(w.html()).not.toContain('/env/flowgate')
    expect(options(w)).toEqual(['', 'p3'])
    expect(requests()).toEqual([LIST, ROOT('p1'), LIST])
  })

  it('a reload keeps a project that is still listed, with no notice; a not-found address stays not found', async () => {
    let w = await open('/settings/project/p1/general')
    await waitFor(w, '[data-panel="project-general"]')
    await w.get('[data-testid="projects-refresh"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/settings/project/p1/general')
    expect(w.find('[data-testid="project-removed"]').exists()).toBe(false)
    expect(text(w, 'project-name')).toBe('Alpha')
    w.unmount()
    w = await open('/settings/project/p404/general')
    await w.get('[data-testid="projects-refresh"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.fullPath).toBe('/settings/project/p404/general')
    expect(w.find('[data-testid="project-not-found"]').exists()).toBe(true)
  })

  it('a failed reload drops the list and the section view, with no stale detail under the error', async () => {
    const w = await open('/settings/project/p1/paths')
    await waitFor(w, '[data-testid="root-effective"]')
    projectState.fail[LIST] = 403
    await w.get('[data-testid="projects-refresh"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="projects-error"]').exists()).toBe(true)
    expect(w.find('[data-panel="project-paths"]').exists()).toBe(false)
    expect(w.html()).not.toContain('/env/flowgate')
  })

  it('the administrator role lost on a shown section: data removed, the overview with a notice, no more reads', async () => {
    const w = await open('/settings/project/p1/git')
    await waitFor(w, '[data-testid="git-repo-url"]')
    setCurrentUserWithCaps({ ...ADMIN, isAdmin: false })
    await waitForPath('/settings')
    expect(w.find('[data-testid="settings-access-notice"]').exists()).toBe(true)
    expect(w.find('[data-panel^="project-"]').exists()).toBe(false)
    expect(w.html()).not.toContain('alpha.git')
    expect(requests()).toEqual([LIST, SETTINGS('p1'), GIT('p1')])
  })

  it('the administrator role lost while the list is out: the late list is dropped and no section read follows', async () => {
    // Only the list answer is held; the capability probe on the same route is answered at once.
    const hold = apiFake.hold()
    apiFake.on('GET /api/v1/projects', (request) => (request.query.status === 'all'
      ? hold.reply
      : apiFake.ok({ projects: projectState.capRows })))
    const w = await open('/settings/project/p1/paths')
    setCurrentUserWithCaps({ ...ADMIN, isAdmin: false })
    await waitForPath('/settings')
    hold.release(apiFake.ok({ projects: projectState.projects }))
    await flushPromises()
    expect(w.find('[data-panel^="project-"]').exists()).toBe(false)
    expect(requests()).toEqual([LIST])
  })

  it('a token still there keeps a loaded screen across the periodic check, with no read of its own', async () => {
    const clock = fakeClock()
    try {
      const w = await open('/settings/project/p1/paths')
      await waitFor(w, '[data-testid="root-effective"]')
      await clock.advance(SESSION_CHECK_MS * 5)
      await flushPromises()
      expect(text(w, 'root-effective')).toBe('/env/flowgate')
      expect(options(w)).toEqual(['p1', 'p3'])
      expect(w.find('[data-testid="projects-session-lost"]').exists()).toBe(false)
      expect(requests()).toEqual([LIST, ROOT('p1')])
    } finally {
      clock.restore()
    }
  })
})

import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import { RouterView } from 'vue-router'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import router from '@/app/router/index'
import ProjectPathsReadView from '@/features/settings/views/ProjectPathsReadView.vue'
import { apiFake } from '@testkit/network/apiFake'
import { waitUntil } from '@testkit/time/waitUntil'
import { callLog, signIn } from '@testkit/seed/features/settings/settingsReplies'
import { GIT, LIST, P1_GIT, P1_ROOT, ROOT, projectState, resetProjectState, seedProjectSettingsAccess, SETTINGS, serveProjects } from '@testkit/seed/features/settings/projectReplies'

// Reads that go wrong or arrive late: a late answer for another project is dropped, and a failure is never shown
// as an empty list, Not set or a success. Retry repeats only the read that failed.

registerAppMessages(i18n)

const Host = defineComponent({ render: () => h(RouterView) })
const ADMIN = { username: 'admin', email: 'admin@flowgate.local', isAdmin: true }

let mark = 0
const requests = (): string[] => callLog().slice(mark).filter((call) => !['GET /auth/me', 'GET /api/v1/workspaces', 'GET /api/v1/projects?status=active', 'POST /auth/refresh'].includes(call) && !call.startsWith('GET /api/v1/me/capabilities'))

async function open(url: string): Promise<VueWrapper> {
  window.history.replaceState({}, '', `/app${url}`)
  mark = apiFake.requests.length
  await router.replace(url)
  const w = mount(Host, { global: { plugins: [i18n, router], stubs: { teleport: true } } })
  await flushPromises()
  return w
}

function allowRefresh() {
  sessionStorage.setItem('fg_refresh_token', 'refresh-projects')
  return apiFake.on('POST /auth/refresh', apiFake.ok({ access_token: 'refreshed-projects', refresh_token: 'refresh-projects-next' }))
}

const waitForPath = (target: string) => waitUntil(() => router.currentRoute.value.path === target)
const waitFor = (w: VueWrapper, selector: string) => waitUntil(() => w.find(selector).exists())
const text = (w: VueWrapper, testid: string) => w.get(`[data-testid="${testid}"]`).text().replace(/\s+/g, ' ').trim()

beforeEach(async () => {
  i18n.global.locale.value = 'ko'
  sessionStorage.clear()
  signIn('token-projects-failures')
  resetProjectState()
  serveProjects(true)
  await seedProjectSettingsAccess(ADMIN)
  window.history.replaceState({}, '', '/app/')
  await router.replace('/')
})

describe('project reads that fail or arrive late', () => {
  it('the p1 root answer is held, the screen moves to p2, then the p1 answer arrives: p2 shows p2 only', async () => {
    const hold = apiFake.hold()
    apiFake.on(ROOT('p1'), hold.reply)
    const w = await open('/settings/project/p1/paths')
    await waitFor(w, '[data-testid="paths-loading"]')
    await w.get('[data-testid="project-include-inactive"]').setValue(true)
    await w.get('[data-testid="project-select"]').setValue('p2')
    await waitForPath('/settings/project/p2/paths')
    await waitFor(w, '[data-testid="root-effective"]')
    expect(text(w, 'root-effective')).toBe('/opt/flowgate/storage')

    hold.release(apiFake.ok(P1_ROOT))
    await flushPromises()
    expect(text(w, 'root-effective')).toBe('/opt/flowgate/storage')
    expect(w.html()).not.toContain('/env/flowgate')
    expect(w.html()).not.toContain('/data/p1-override')
    expect(w.findAllComponents(ProjectPathsReadView)).toHaveLength(1)
    expect(requests()).toEqual([LIST, ROOT('p1'), ROOT('p2')])
  })

  it('the p1 git answer is held, the screen moves to p3, then the p1 answer arrives: it never appears on p3', async () => {
    const hold = apiFake.hold()
    apiFake.on(GIT('p1'), hold.reply)
    const w = await open('/settings/project/p1/git')
    await waitFor(w, '[data-testid="git-loading"]')
    await w.get('[data-testid="project-select"]').setValue('p3')
    await waitForPath('/settings/project/p3/git')
    await waitFor(w, '[data-testid="git-repo-url"]')
    hold.release(apiFake.ok(P1_GIT))
    await flushPromises()
    expect(text(w, 'git-repo-url')).toBe('git@git.example.com:team/charlie.git')
    expect(w.html()).not.toContain('alpha.git')
    expect(w.html()).not.toContain('Alpha Bot')
  })

  it.each([
    [401, '로그인이 필요하거나 세션이 만료되어 프로젝트 목록을 불러오지 못했습니다.'],
    [403, '프로젝트 목록을 볼 권한이 없습니다.'],
    [500, '프로젝트 목록을 불러오지 못했습니다.'],
  ])('a list answered %i is an error with retry: never the empty list, no detail read; retry repeats the list only', async (status, title) => {
    const refresh = status === 401 ? allowRefresh() : null
    projectState.fail[LIST] = status
    for (const url of ['/settings/project/p1/paths', '/settings/project']) {
      const w = await open(url)
      expect(w.get('[data-testid="projects-error"] .ui-error-state-title').text()).toBe(title)
      expect(w.find('[data-testid="projects-empty"]').exists()).toBe(false)
      expect(w.find('[data-testid="project-not-found"]').exists()).toBe(false)
      expect(w.find('[data-project-row]').exists()).toBe(false)
      expect(requests()).toEqual(status === 401 ? [LIST, LIST] : [LIST])
      delete projectState.fail[LIST]
      await w.get('[data-testid="projects-retry"]').trigger('click')
      await flushPromises()
      expect(w.find('[data-testid="projects-error"]').exists()).toBe(false)
      expect(requests()[status === 401 ? 2 : 1]).toBe(LIST)
      projectState.fail[LIST] = status
      w.unmount()
    }
    if (refresh) expect(refresh.requests).toHaveLength(2)
  })

  it('only an actual empty projects list is the empty list', async () => {
    projectState.projects = [{ project_id: '__SYSTEM__', project_name: 'System', description: null, is_active: 1, modules: [] }]
    const w = await open('/settings/project')
    expect(text(w, 'projects-empty')).toBe('등록된 프로젝트가 없습니다.')
    expect(w.find('[data-testid="projects-error"]').exists()).toBe(false)
  })

  it('a list answer without the contract shape is an error, not an empty list', async () => {
    projectState.listBody = { items: [] }
    const w = await open('/settings/project')
    expect(w.get('[data-testid="projects-error"]').text()).toContain('서버 응답에 필요한 값이 없습니다.')
    expect(w.find('[data-testid="projects-empty"]').exists()).toBe(false)
  })

  it.each([
    [401, '로그인이 필요하거나 세션이 만료되어 저장 경로를 불러오지 못했습니다.'],
    [403, '이 프로젝트의 저장 경로를 볼 권한이 없습니다.'],
    [500, '저장 경로를 불러오지 못했습니다.'],
  ])('the storage root answered %i: an error, never Not configured; retry repeats this read only', async (status, title) => {
    const refresh = status === 401 ? allowRefresh() : null
    projectState.fail[ROOT('p1')] = status
    const w = await open('/settings/project/p1/paths')
    await waitFor(w, '[data-testid="paths-error"]')
    expect(w.get('[data-testid="paths-error"] .ui-error-state-title').text()).toBe(title)
    expect(w.find('[data-testid="root-configured"]').exists()).toBe(false)
    expect(w.text()).not.toContain('미설정')
    delete projectState.fail[ROOT('p1')]
    await w.get('[data-testid="paths-retry"]').trigger('click')
    await flushPromises()
    expect(text(w, 'root-effective')).toBe('/env/flowgate')
    expect(requests()).toEqual(status === 401 ? [LIST, ROOT('p1'), ROOT('p1'), ROOT('p1')] : [LIST, ROOT('p1'), ROOT('p1')])
    if (refresh) expect(refresh.requests).toHaveLength(1)
  })

  it.each([
    [401, '로그인이 필요하거나 세션이 만료되어 Git 설정을 불러오지 못했습니다.'],
    [403, '이 프로젝트의 Git 설정을 볼 권한이 없습니다.'],
    [500, 'Git 설정을 불러오지 못했습니다.'],
  ])('the git config answered %i: an error, never "Gitis not configured"', async (status, title) => {
    const refresh = status === 401 ? allowRefresh() : null
    projectState.fail[GIT('p1')] = status
    const w = await open('/settings/project/p1/git')
    await waitFor(w, '[data-testid="git-error"]')
    expect(w.get('[data-testid="git-error"] .ui-error-state-title').text()).toBe(title)
    expect(w.find('[data-testid="git-unconfigured"]').exists()).toBe(false)
    expect(w.text()).not.toContain('Git이 설정되지 않았습니다')
    expect(requests()).toEqual(status === 401 ? [LIST, SETTINGS('p1'), GIT('p1'), GIT('p1')] : [LIST, SETTINGS('p1'), GIT('p1')])
    if (refresh) expect(refresh.requests).toHaveLength(1)
  })

  it('an answer for another project or without the contract fields is an error', async () => {
    projectState.roots.p1 = { ...P1_ROOT, project_id: 'p3' }
    projectState.gits.p3 = { ok: true, configured: true, config: null }
    let w = await open('/settings/project/p1/paths')
    await waitFor(w, '[data-testid="paths-error"]')
    expect(text(w, 'paths-error')).toContain('서버 응답에 필요한 값이 없습니다.')
    w.unmount()
    w = await open('/settings/project/p3/git')
    await waitFor(w, '[data-testid="git-error"]')
    expect(text(w, 'git-error')).toContain('서버 응답에 필요한 값이 없습니다.')
    expect(w.find('[data-testid="git-unconfigured"]').exists()).toBe(false)
  })
})

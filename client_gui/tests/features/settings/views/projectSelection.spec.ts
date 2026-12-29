import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import { RouterView } from 'vue-router'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import router from '@/app/router/index'
import { PROJECT_ACTIONS, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { apiFake } from '@testkit/network/apiFake'
import { waitUntil } from '@testkit/time/waitUntil'
import { callLog, signIn } from '@testkit/seed/features/settings/settingsReplies'
import { GIT, LIST, ROOT, projectState, resetProjectState, seedProjectSettingsAccess, SETTINGS, serveProjects } from '@testkit/seed/features/settings/projectReplies'

// The Project selection area with its all-projects table, and the General / Storage paths / Git sections on the
// real /app router. Only the transport is replaced; every read is recorded so each screen's request list is checked.

registerAppMessages(i18n)

const Host = defineComponent({ render: () => h(RouterView) })
const ADMIN = { username: 'admin', email: 'admin@flowgate.local', isAdmin: true }

let mark = 0
/** The project-screen requests since the screen was opened (the capability probe is not one of them). */
const requests = (): string[] => callLog().slice(mark).filter((call) => !['GET /auth/me', 'GET /api/v1/workspaces', 'GET /api/v1/projects?status=active'].includes(call) && !call.startsWith('GET /api/v1/me/capabilities'))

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
const subnav = (w: VueWrapper) => w.findAll('.subnav [data-subnav]').map((i) => i.attributes('data-subnav'))

/** A section panel offers no input and no change control: only Reload / Retry. */
function expectReadOnly(w: VueWrapper, panel: string) {
  const el = w.get(`[data-panel="${panel}"]`)
  expect(el.findAll('input, select, textarea, form')).toHaveLength(0)
  for (const b of el.findAll('button')) expect(b.attributes('data-testid')).toMatch(/-(refresh|retry)$/)
}

beforeEach(async () => {
  i18n.global.locale.value = 'ko'
  sessionStorage.clear()
  signIn('token-projects-selection')
  resetProjectState()
  serveProjects(true)
  await seedProjectSettingsAccess(ADMIN)
  window.history.replaceState({}, '', '/app/')
  await router.replace('/')
})

describe('the project selection', () => {
  it('the list is read once, active projects by default, with a selection hint and no detail read', async () => {
    projectState.capRows = [{ project_id: 'p1', capabilities: wireBlock(PROJECT_ACTIONS, 'role_admin') }]
    await seedProjectSettingsAccess({ username: 'p-admin', email: null, isAdmin: false })
    const w = await open('/settings/project')
    expect(requests()).toEqual([LIST])
    expect(w.find('[data-panel="project-select"]').exists()).toBe(true)
    expect(options(w)).toEqual(['', 'p1', 'p3']) // the placeholder, then active rows; __SYSTEM__ dropped
    expect(w.get('[data-testid="project-select"] option[value=""]').attributes('disabled')).toBeDefined()
    expect(w.get('.fgs-check').text()).toContain('비활성 포함 (1)')
    expect(text(w, 'project-filter-hint')).toContain('서버 권한 필터가 아닙니다')
    expect(text(w, 'project-select-hint')).toBe('조회할 프로젝트를 선택하세요.')
    expect(subnav(w)).toEqual([]) // no section before a project is chosen
    expect(w.find('[data-panel="project-general"]').exists()).toBe(false)

    await w.get('[data-testid="project-include-inactive"]').setValue(true)
    expect(options(w)).toEqual(['', 'p1', 'p2', 'p3'])
    expect(w.get('[data-testid="project-select"] option[value="p2"]').text()).toBe('Bravo (archived) (비활성)') // the name; the ID stays in the URL
    expect(requests()).toEqual([LIST]) // the filter is the screen's own rule: no new request
  })

  it('choosing a project opens its general section from the list row; changing project keeps the section', async () => {
    const w = await open('/settings/project')
    await w.get('[data-testid="project-select"]').setValue('p1')
    await waitForPath('/settings/project/p1/general')
    await waitFor(w, '[data-panel="project-general"]')
    expect(text(w, 'project-name')).toBe('Alpha')
    expect(w.find('[data-panel="project-select"]').exists()).toBe(false) // the section alone, no second panel above it
    expect(requests()).toEqual([LIST])

    await router.push('/settings/project/p1/paths')
    await waitFor(w, '[data-testid="root-effective"]')
    await w.get('[data-testid="project-select"]').setValue('p3')
    await waitForPath('/settings/project/p3/paths')
    await waitFor(w, '[data-testid="root-effective"]')
    expect(text(w, 'root-effective')).toBe('/srv/flowgate-system')
    expect(requests()).toEqual([LIST, ROOT('p1'), ROOT('p3')]) // the list is read once per entry
  })

  it('the general section opened directly shows the list row fields, no internal ID and no request of its own', async () => {
    const w = await open('/settings/project/p1/general')
    await waitFor(w, '[data-panel="project-general"]')
    expect(w.find('[data-testid="project-id"]').exists()).toBe(false)
    expect(text(w, 'project-name')).toBe('Alpha')
    expect(text(w, 'project-description')).toBe('First project')
    expect(text(w, 'project-status')).toBe('활성')
    expect(w.findAll('[data-testid="project-module"]').map((m) => m.text())).toEqual(['Version 1 (v01)', 'v02'])
    expect(subnav(w)).toEqual(['general', 'paths', 'git', 'members'])
    expect(w.get('.subnav [data-subnav="general"]').attributes('aria-current')).toBe('page')
    expect(w.get('.subnav [data-subnav="paths"]').attributes('href')).toBe('/app/settings/project/p1/paths')
    expect(w.get('[data-panel="project-general"] .fgs-phead').text()).toContain('Alpha')
    expect(w.find('.crumbs').exists()).toBe(false)
    expect((w.get('[data-testid="project-select"]').element as HTMLSelectElement).value).toBe('p1')
    expectReadOnly(w, 'project-general')
    expect(w.text()).not.toContain('#ff0000') // only the five contract fields are shown
    expect(requests()).toEqual([LIST])
  })

  it('an inactive project opened directly shows as inactive and stays in the picker under the active filter', async () => {
    const w = await open('/settings/project/p2/general')
    await waitFor(w, '[data-panel="project-general"]')
    expect(text(w, 'project-status')).toBe('비활성')
    expect(text(w, 'project-description')).toBe('설명 없음')
    expect(text(w, 'project-modules')).toBe('모듈 없음')
    expect(options(w)).toEqual(['p1', 'p2', 'p3'])
    expect(requests()).toEqual([LIST])
  })

  it('the paths section reads only the storage root of that project', async () => {
    const w = await open('/settings/project/p1/paths')
    await waitFor(w, '[data-testid="root-effective"]')
    expect(requests()).toEqual([LIST, ROOT('p1')])
  })

  it('the git section reads only the git config and the commit message style of that project', async () => {
    const w = await open('/settings/project/p1/git')
    await waitFor(w, '[data-testid="git-repo-url"]')
    expect(requests()).toEqual([LIST, SETTINGS('p1'), GIT('p1')])
  })

  it.each(['general', 'paths', 'git'])('an unknown project shows not-found for %s and reads no detail', async (section) => {
    const w = await open(`/settings/project/p404/${section}`)
    expect(router.currentRoute.value.fullPath).toBe(`/settings/project/p404/${section}`)
    expect(text(w, 'project-not-found')).toContain('프로젝트를 찾을 수 없습니다')
    expect(text(w, 'project-not-found')).toContain('p404')
    expect(w.find('[data-panel^="project-"]:not([data-panel="project-select"])').exists()).toBe(false)
    expect(subnav(w)).toEqual([])
    expect(requests()).toEqual([LIST])
  })

  it('a project URL without a section is not a screen: it goes to the settings overview', async () => {
    await open('/settings/project/p1')
    await waitForPath('/settings')
    expect(router.currentRoute.value.fullPath).toBe('/settings')
    expect(requests()).toEqual(['GET /api/v1/system/agents']) // no project request; the overview's Needs attention read only
  })

  it('the former all-projects address opens the selection with the read-only table; a row opens its general section', async () => {
    const w = await open('/settings/system/projects')
    await waitFor(w, '[data-card="all-projects"]')
    await waitForPath('/settings/project')
    expect(router.currentRoute.value.fullPath).toBe('/settings/project')
    expect(requests()).toEqual([LIST])
    expect(w.find('.subnav [data-subnav="projects"]').exists()).toBe(false)
    expect(w.find('[data-testid="project-select-hint"]').exists()).toBe(false)
    const table = w.get('[data-panel="project-select"] [data-card="all-projects"]')
    const rows = table.findAll('[data-project-row]')
    expect(rows.map((r) => r.attributes('data-project-row'))).toEqual(['p1', 'p2', 'p3'])
    expect(rows.map((r) => Array.from(r.element.children).slice(0, 5).map((c) => c.textContent?.trim()))).toEqual([
      ['p1', 'Alpha', 'First project', '활성', 'v01, v02'],
      ['p2', 'Bravo (archived)', '—', '비활성', '—'],
      ['p3', 'Charlie', '—', '활성', 'main'],
    ])
    expect(rows[1].attributes('href')).toBe('/app/settings/project/p2/general')
    expect(table.findAll('input, select, textarea, form')).toHaveLength(0)
    expect(table.findAll('button').map((b) => b.attributes('data-filter'))).toEqual(['all', 'active', 'inactive'])

    await w.get('[data-filter="inactive"]').trigger('click')
    expect(w.findAll('[data-project-row]').map((r) => r.attributes('data-project-row'))).toEqual(['p2'])
    await w.get('[data-filter="active"]').trigger('click')
    expect(w.findAll('[data-project-row]').map((r) => r.attributes('data-project-row'))).toEqual(['p1', 'p3'])
    await w.get('[data-filter="all"]').trigger('click')
    expect(table.findAll('button')).toHaveLength(3) // read only: the three filter chips are the only controls
    expect(requests()).toEqual([LIST])

    await w.get('[data-project-row="p2"]').trigger('click')
    await waitForPath('/settings/project/p2/general')
    await waitFor(w, '[data-panel="project-general"]')
    expect(text(w, 'project-name')).toBe('Bravo (archived)')
    expect(text(w, 'project-status')).toBe('비활성')
    expect(w.find('[data-card="all-projects"]').exists()).toBe(false) // the section alone once a project is open
    expect(requests()).toEqual([LIST]) // the same selection area keeps its list; no storage root or git read
  })

  it('the old all-projects address redirects to the project selection with the table and no system entry for it', async () => {
    const w = await open('/settings/system/projects')
    await waitFor(w, '[data-card="all-projects"]')
    expect(router.currentRoute.value.fullPath).toBe('/settings/project')
    expect(w.find('[data-panel="project-select"]').exists()).toBe(true)
    expect(w.findAll('[data-card="all-projects"] [data-project-row]').map((r) => r.attributes('data-project-row'))).toEqual(['p1', 'p2', 'p3'])
    expect(w.find('.subnav [data-subnav="projects"]').exists()).toBe(false)
    expect(requests()).toEqual([LIST])
  })

  it('a project administrator without system.settings.read sees the picker but never the all-projects table, also through the old address', async () => {
    projectState.capRows = [{ project_id: 'p1', capabilities: wireBlock(PROJECT_ACTIONS, 'role_admin') }]
    await seedProjectSettingsAccess({ username: 'p-admin', email: null, isAdmin: false })
    for (const url of ['/settings/project', '/settings/system/projects']) {
      await router.replace('/')
      const w = await open(url)
      await waitForPath('/settings/project')
      await waitFor(w, '[data-testid="project-select-hint"]')
      expect(router.currentRoute.value.fullPath).toBe('/settings/project')
      expect(w.find('[data-testid="settings-access-notice"]').exists()).toBe(false)
      expect(w.find('[data-panel="project-select"]').exists()).toBe(true)
      expect(options(w)).toEqual(['', 'p1', 'p3']) // the picker itself stays as it was
      expect(w.find('[data-card="all-projects"]').exists()).toBe(false)
      expect(w.find('[data-project-row]').exists()).toBe(false)
      expect(w.text()).not.toContain('First project') // no description / module column of the table
      w.unmount()
    }
  })

  it('a project member refused the settings is sent back from the old address, with no list read', async () => {
    projectState.capRows = [{
      project_id: 'p1',
      capabilities: wireBlock(PROJECT_ACTIONS, 'role_viewer', {
        'project.settings.read': { reason: 'role_limit', minimum_role: 'role_admin' },
        'project.member.read': { reason: 'role_limit', minimum_role: 'role_admin' },
      }),
    }]
    await seedProjectSettingsAccess({ username: 'member', email: null, isAdmin: false })
    const w = await open('/settings/system/projects')
    await waitForPath('/settings')
    expect(router.currentRoute.value.fullPath).toBe('/settings')
    expect(w.find('[data-card="all-projects"]').exists()).toBe(false)
    expect(requests().filter((r) => r.startsWith('GET /api/v1/projects'))).toEqual([])
  })

  it('the settings hub lists the project entry, and the all-projects table is not in the system group', async () => {
    const hub = await open('/settings')
    expect(hub.findAll('[data-scope-card]').map((c) => c.attributes('data-scope-card'))).toEqual(['me', 'manage', 'project', 'system'])
    expect(hub.get('[data-scope-card="project"] a').attributes('href')).toBe('/app/settings/project')
    expect(hub.get('[data-scope-card="project"]').findAll('.tag').map((t) => t.text())).toEqual(['프로젝트 선택'])
    expect(hub.get('[data-scope-card="system"]').findAll('.tag').map((t) => t.text())).toEqual(['일반', '접속', '보안 키', '로그 · 진단', '음성 입력', 'AI 작업', '명령 실행', '도구 설치', '환경변수 · PATH', '시스템 에이전트'])
    expect(hub.text()).not.toContain('전체 프로젝트')
    expect(requests()).toEqual(['GET /api/v1/system/agents'])
  })
})

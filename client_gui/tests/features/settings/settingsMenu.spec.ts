import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import {
  ADMIN, HUB_ADMIN_READ, NON_ADMINS, PERMISSION_LIST_READS, enterDirectly, expectNoRetiredOrInertEntries, hrefs, settingsRequests, startSession,
} from '@testkit/seed/features/settings/settingsAccessFixtures'
import { setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { waitUntil } from '@testkit/time/waitUntil'

// The real app router with the real settings screens: the hub, the scope tabs and the system sub-navigation follow
// what the server allows the person.

beforeEach(async () => {
  setCurrentUserWithCaps(null)
  await startSession()
})
afterEach(() => setCurrentUserWithCaps(null))

describe('settings menu by permission', () => {
  it('shows an administrator the personal agents, user and team management, project selection and the system pages; no workspace, retired or coming-soon entry', async () => {
    setCurrentUserWithCaps(ADMIN)
    const hub = await enterDirectly('/settings')
    expect(hub.findAll('[data-scope-card]').map((c) => c.attributes('data-scope-card'))).toEqual(['me', 'manage', 'project', 'system'])
    expect(hub.get('[data-scope-card="manage"] a').attributes('href')).toBe('/app/settings/manage/users')
    expect(hub.get('[data-scope-card="manage"]').findAll('.tag').map((t) => t.text())).toEqual(['사용자', '팀'])
    expect(hub.get('[data-scope-card="project"] a').attributes('href')).toBe('/app/settings/project')
    expect(hub.get('[data-scope-card="project"]').findAll('.tag').map((t) => t.text())).toEqual(['프로젝트 선택'])
    expect(hub.get('[data-scope-card="me"] a').attributes('href')).toBe('/app/settings/me/account')
    expect(hub.get('[data-scope-card="me"]').findAll('.tag').map((t) => t.text())).toEqual(['계정 · 화면', '테마', '에이전트', '카드 실행 시간', '보안 · 세션'])
    expect(hub.get('[data-scope-card="system"] a').attributes('href')).toBe('/app/settings/system/general')
    expect(hub.get('[data-scope-card="system"]').findAll('.tag').map((t) => t.text())).toEqual(['일반', '접속', '보안 키', '로그 · 진단', '음성 입력', '도구 설치', 'AI 작업', '명령 실행', '환경변수 · PATH', '시스템 에이전트'])
    expectNoRetiredOrInertEntries(hub)
    // The permission probes plus the administrator's needs-attention read.
    expect(settingsRequests()).toEqual([...PERMISSION_LIST_READS, ...HUB_ADMIN_READ])
    hub.unmount()

    const page = await enterDirectly('/settings/manage/users')
    expect(page.findAll('[data-scope]').map((t) => t.attributes('data-scope'))).toEqual(['me', 'manage', 'project', 'system'])
    // System administrators may manage teams even without an available workspace.
    expect(page.findAll('.subnav [data-subnav]').map((i) => i.attributes('data-subnav'))).toEqual(['users', 'teams'])
    expect(page.get('.subnav [data-subnav="users"]').attributes('aria-current')).toBe('page')
    expect(page.find('.subnav [data-subnav="projects"]').exists()).toBe(false)
    hrefs(page).forEach((href) => expect(href).not.toMatch(/\/settings\/system\/(users|projects)/))
    page.unmount()

    const system = await enterDirectly('/settings/system/general')
    await waitUntil(() => system.find('.subnav [data-subnav]').exists())
    expect(system.findAll('.subnav [data-subnav]').map((i) => i.attributes('data-subnav'))).toEqual(['general', 'connection', 'keys', 'logs', 'voice', 'tools', 'work', 'commands', 'env', 'agents'])
    // the pages under their group headings; the accounts heading went with Users and All projects
    expect(system.findAll('.subnav-group').map((g) => g.text())).toEqual(['서버', 'AI · 명령 실행'])
    for (const href of hrefs(system)) expect(href).not.toMatch(/\/settings\/(workspaces|system\/security)/)
    for (const key of ['storage', 'environment', 'security', 'info', 'workspace']) {
      expect(system.find(`[data-subnav="${key}"]`).exists()).toBe(false)
    }
  })

  it.each(NON_ADMINS)('%s: shows personal pages only, with no project, all-projects or system link and no disabled card', async (_label, person) => {
    setCurrentUserWithCaps(person)
    const hub = await enterDirectly('/settings')
    expect(hub.findAll('[data-scope-card]').map((c) => c.attributes('data-scope-card'))).toEqual(['me'])
    expect(hub.get('[data-scope-card="me"]').findAll('.tag').map((t) => t.text())).toEqual(['계정 · 화면', '테마', '에이전트', '카드 실행 시간', '보안 · 세션'])
    expect(hrefs(hub).filter((href) => /\/settings\/(system|project|manage)/.test(href))).toEqual([])
    expect(hub.find('[data-testid="settings-hub-empty"]').exists()).toBe(false)
    expectNoRetiredOrInertEntries(hub)
    expect(settingsRequests()).toEqual(PERMISSION_LIST_READS)
  })
})

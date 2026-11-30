import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { setCurrentUser, type CapabilityBlock } from '@/core/auth/currentUser'
import * as api from '@/features/settings/api'
import { loadSettingsAccess, resetSettingsAccess } from '@/features/settings/capabilities'
import MyAccessSection from '@/features/settings/components/MyAccessSection.vue'
import { SETTINGS_PAGES } from '@/features/settings/settingsMenu'
import ProjectMembersView from '@/features/settings/views/ProjectMembersView.vue'
import TeamsView from '@/features/settings/views/TeamsView.vue'
import WorkspaceDetailView from '@/features/settings/views/WorkspaceDetailView.vue'
import { SettingsRequestError } from '@/features/settings/api'
import type { ChangeImpactRow, ChangeMode, ProjectRow } from '@/features/settings/types'

// v02test.0090 card 5 — 설정 › 팀, 설정 › 프로젝트 › 멤버 and 내 설정 › 계정 (내 팀 · 프로젝트 · 역할)
// with the api adapter mocked. A change is a request function that answers a preview for
// { preview: true } and the applied answer for { revision }, like the adapter's ChangeRequest.

vi.mock('@/features/settings/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/settings/api')>()
  const mocked: Record<string, unknown> = { SettingsRequestError: actual.SettingsRequestError }
  for (const [name, value] of Object.entries(actual)) {
    if (typeof value === 'function' && name !== 'SettingsRequestError') mocked[name] = vi.fn()
  }
  return mocked
})

registerAppMessages(i18n)
const m = vi.mocked(api)

const SYSTEM_ACTIONS = ['system.settings.read', 'system.user.read']
const WORKSPACE_ACTIONS = ['workspace.view', 'workspace.member.manage', 'workspace.team.manage']
const MEMBER_ACTIONS = ['project.member.read', 'project.member.manage']

function block(all: string[], allowed: string[], extra: Partial<CapabilityBlock> = {}): CapabilityBlock {
  return { role: null, actions: Object.fromEntries(all.map((id) => [id, allowed.includes(id) ? { allowed: true } : { allowed: false, reason: 'role_limit' }])), ...extra }
}

const ME = { username: 'pa', email: null, isAdmin: false, capabilities: block(SYSTEM_ACTIONS, []) }

const PROJECT: ProjectRow = { project_id: 'p1', project_name: 'P1', description: null, is_active: true, modules: [] }

/** The two lists the screens read their capabilities from. */
async function serveLists(workspaceAllowed: string[], projectCaps: CapabilityBlock) {
  m.listWorkspaces.mockResolvedValue({
    can_create: false,
    workspaces: [{
      workspace_id: 'w1', name: 'WS 1', status: 'active', is_default: true, member_count: 3, project_count: 1, ai_policy_mode: 'off', owner: null,
      my_role: 'admin', can_manage: true, can_admin: false, capabilities: block(WORKSPACE_ACTIONS, workspaceAllowed),
    }],
  } as never)
  m.listAllProjects.mockResolvedValue([{ project_id: 'p1', project_name: 'P1', description: null, is_active: 1, modules: [], capabilities: projectCaps }] as never)
  resetSettingsAccess()
  await loadSettingsAccess(true)
}

function changeRequest(result: unknown, impact: ChangeImpactRow[] = []) {
  return vi.fn(async (mode: ChangeMode) => ('preview' in mode ? { revision: 5, impact } : { revision: 6, result }))
}

let wrapper: VueWrapper | null = null

async function mountView(component: object, props: Record<string, unknown> = {}) {
  const router = createRouter({
    history: createMemoryHistory('/app'),
    routes: [{ path: '/:rest(.*)*', component: { template: '<div />' } }, ...SETTINGS_PAGES.map((p) => ({ path: p.path, name: p.routeName, component: { template: '<div />' } }))],
  })
  await router.push('/settings')
  wrapper = mount(component as never, { props, global: { plugins: [i18n, router], stubs: { teleport: true } } })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  i18n.global.locale.value = 'ko'
  for (const fn of Object.values(m)) if (typeof fn === 'function' && 'mockReset' in fn) (fn as ReturnType<typeof vi.fn>).mockReset()
  m.isPreview.mockImplementation(((answer: object) => 'impact' in answer) as never)
  setCurrentUser(ME)
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  resetSettingsAccess()
  setCurrentUser(null)
})

// ── 설정 › 팀 ───────────────────────────────────────────────────────────────────
describe('설정 › 팀', () => {
  const WS1 = { workspace_id: 'w1', name: 'WS 1', status: 'active', role: 'member' }
  const WS2 = { workspace_id: 'w2', name: 'WS 2', status: 'active', role: 'admin' }
  const TEAMS = [
    { team_id: 't1', name: '디자인팀', is_active: true, member_count: 2, workspaces: [WS1, WS2] },
    { team_id: 't2', name: 'QA팀', is_active: false, member_count: 0, workspaces: [] },
  ]
  const U1 = { user_id: 'u1', username: '김하나', email: null, state: 'active' }
  const U2 = { user_id: 'u2', username: '이두리', email: null, state: 'active' }
  const DETAILS: Record<string, unknown> = {
    t1: { ...TEAMS[0], members: [U1, U2], workspaces: [WS1, WS2], project_roles: [{ project_id: 'p1', project_name: 'P1', workspace_id: 'w1', role_id: 'role_developer' }], can_manage: true },
    t2: { ...TEAMS[1], members: [], workspaces: [], project_roles: [], can_manage: true },
  }

  async function open(canManage = true) {
    await serveLists(['workspace.view', 'workspace.member.manage'], block(MEMBER_ACTIONS, MEMBER_ACTIONS))
    m.listTeams.mockResolvedValue({ teams: TEAMS, can_manage: canManage } as never)
    m.getTeam.mockImplementation((async (id: string) => DETAILS[id]) as never)
    m.listSystemUsers.mockResolvedValue({
      users: [
        { ...U1, is_admin: true },
        { ...U2, is_admin: false },
        { user_id: 'u3', username: '박세나', email: null, state: 'active', is_admin: false },
        { user_id: 'u4', username: '최꺼짐', email: null, state: 'disabled', is_admin: false },
      ],
    } as never)
    return mountView(TeamsView)
  }

  it('lists all teams with their people, added workspaces and the project roles they hold; no workspace picker', async () => {
    const w = await open()
    expect(m.listTeams).toHaveBeenCalledWith()
    expect(w.findAll('[data-team]').map((r) => r.attributes('data-team'))).toEqual(['t1', 't2'])
    expect(w.get('[data-team="t1"] [data-testid="team-people"]').text()).toBe('2')
    expect(w.get('[data-team="t1"] [data-testid="team-workspaces"]').text()).toBe('WS 1 · WS 2')
    expect(w.get('[data-team="t1"] [data-testid="team-roles"]').text()).toBe('P1 개발자')
    expect(w.get('[data-team="t2"]').text()).toContain('꺼짐')
    expect(w.find('[data-testid="team-workspace-pick"]').exists()).toBe(false)
  })

  it('shows the workspaces a team was added to, read only, with the team role', async () => {
    const w = await open()
    await w.get('[data-team="t1"]').trigger('click')
    expect(w.findAll('[data-card="team-workspaces"] [data-workspace]').map((r) => r.attributes('data-workspace'))).toEqual(['w1', 'w2'])
    expect(w.findAll('[data-testid="team-workspace-role"]').map((r) => r.text())).toEqual(['멤버', '관리자'])
    await w.get('[data-team="t2"]').trigger('click')
    expect(w.find('[data-testid="team-workspaces-empty"]').exists()).toBe(true)
  })

  it('makes a team with the name only: preview, apply with the revision, then the list is read again', async () => {
    const w = await open()
    const create = changeRequest({ team_id: 't9', name: '개발팀', is_active: true })
    m.createTeam.mockReturnValue(create)
    await w.get('[data-testid="team-create"]').trigger('click')
    expect(w.find('[data-testid="team-workspace"]').exists()).toBe(false)
    await w.get('[data-testid="team-name"]').setValue('개발팀')
    await w.get('[data-testid="team-name-confirm"]').trigger('click')
    await flushPromises()
    expect(m.createTeam).toHaveBeenCalledWith('개발팀')
    expect(create.mock.calls).toEqual([[{ preview: true }], [{ revision: 5 }]])
    expect(m.listTeams).toHaveBeenCalledTimes(2)
  })

  it('puts any active user in and takes one out', async () => {
    const w = await open()
    const add = changeRequest(null)
    const remove = changeRequest(null)
    m.addTeamMember.mockReturnValue(add)
    m.removeTeamMember.mockReturnValue(remove)
    await w.get('[data-team="t1"]').trigger('click')
    expect(w.get('[data-testid="team-detail-name"]').text()).toBe('디자인팀')
    const options = w.findAll('[data-testid="team-member-pick"] option').map((o) => o.text())
    expect(options).toContain('박세나')
    expect(options).not.toContain('이두리') // already in the team
    expect(options).not.toContain('최꺼짐') // turned off

    await w.get('[data-testid="team-member-pick"]').setValue('u3')
    await w.get('[data-testid="team-member-add"]').trigger('click')
    await flushPromises()
    expect(m.addTeamMember).toHaveBeenCalledWith('t1', 'u3')
    expect(add.mock.calls).toEqual([[{ preview: true }], [{ revision: 5 }]])

    await w.get('[data-testid="team-member-remove-u2"]').trigger('click')
    await flushPromises()
    expect(m.removeTeamMember).toHaveBeenCalledWith('t1', 'u2')
  })

  it('turning a team off asks first and shows who is affected', async () => {
    const w = await open()
    const disable = changeRequest(null, [{ user_id: 'u2', project_id: 'p1', before: 'role_developer', after: null, gained: [], lost: ['project.document.update'] }])
    m.disableTeam.mockReturnValue(disable)
    await w.get('[data-team="t1"]').trigger('click')
    await w.get('[data-testid="team-disable"]').trigger('click')
    await flushPromises()
    expect(m.disableTeam).toHaveBeenCalledWith('t1')
    expect(disable.mock.calls).toEqual([[{ preview: true }]])
    const row = w.get('[data-testid="impact-row"]')
    expect(row.text()).toContain('이두리')
    expect(row.get('[data-testid="impact-role"]').text()).toBe('개발자 → 권한 없음')
    await w.get('[data-testid="impact-apply"]').trigger('click')
    await flushPromises()
    expect(disable.mock.calls).toEqual([[{ preview: true }], [{ revision: 5 }]])
  })

  it('is read only for anyone but a system administrator: no change button is on, no user list is read', async () => {
    const w = await open(false)
    expect(w.find('[data-testid="teams-read-only"]').exists()).toBe(true)
    expect(m.listSystemUsers).not.toHaveBeenCalled()
    expect(w.get('[data-testid="team-create"]').attributes('disabled')).toBeDefined()
    await w.get('[data-team="t1"]').trigger('click')
    expect(w.get('[data-testid="team-rename"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-testid="team-disable"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-testid="team-member-remove-u1"]').attributes('disabled')).toBeDefined()
    expect(w.find('[data-testid="team-member-add"]').exists()).toBe(false)
    expect(w.findAll('[data-card="team-workspaces"] [data-workspace]')).toHaveLength(2)
  })

  // v02test.0090 F90-46 — a short window: the list panel is only as tall as its rows, and a click on a
  // team scrolls the screen down to the team's panel. jsdom has no scrollIntoView, so record the calls.
  describe('on a short window', () => {
    let scrolled: { el: Element; options: unknown }[] = []
    beforeEach(() => {
      scrolled = []
      Object.defineProperty(Element.prototype, 'scrollIntoView', {
        value: function (this: Element, options?: unknown) { scrolled.push({ el: this, options }) },
        configurable: true,
        writable: true,
      })
    })
    afterEach(() => {
      delete (Element.prototype as unknown as Record<string, unknown>).scrollIntoView
    })

    it('a click on a team scrolls down to its panel with the title line at the top, again on the same team', async () => {
      const w = await open()
      expect(scrolled).toHaveLength(0) // opening the screen never scrolls
      await w.get('[data-team="t1"]').trigger('click')
      await flushPromises()
      expect(scrolled).toHaveLength(1)
      expect(scrolled[0].el).toBe(w.get('[data-panel="team-detail"]').element)
      expect(scrolled[0].options).toEqual({ block: 'start', behavior: 'smooth' })
      expect(w.get('[data-testid="team-detail-name"]').text()).toBe('디자인팀')

      await w.get('[data-team="t1"]').trigger('click') // already picked
      await flushPromises()
      expect(scrolled).toHaveLength(2)

      await w.get('[data-team="t2"]').trigger('click')
      await flushPromises()
      expect(scrolled).toHaveLength(3)
      expect(scrolled[2].el).toBe(w.get('[data-panel="team-detail"]').element)
      expect(w.get('[data-testid="team-detail-name"]').text()).toBe('QA팀')
    })

    it('a new team is picked and scrolled to after the list is read again; the reading itself does not scroll', async () => {
      const w = await open()
      const NEW = { team_id: 't9', name: '개발팀', is_active: true, member_count: 0, workspaces: [] }
      m.listTeams.mockResolvedValue({ teams: [...TEAMS, NEW], can_manage: true } as never)
      m.getTeam.mockImplementation((async (id: string) => (id === 't9' ? { ...NEW, members: [], workspaces: [], project_roles: [], can_manage: true } : DETAILS[id])) as never)
      m.createTeam.mockReturnValue(changeRequest(NEW))
      await w.get('[data-testid="team-create"]').trigger('click')
      await w.get('[data-testid="team-name"]').setValue('개발팀')
      await w.get('[data-testid="team-name-confirm"]').trigger('click')
      await flushPromises()
      expect(m.listTeams).toHaveBeenCalledTimes(2)
      expect(w.get('[data-testid="team-detail-name"]').text()).toBe('개발팀')
      expect(scrolled).toHaveLength(1)
      expect(scrolled[0].el).toBe(w.get('[data-panel="team-detail"]').element)
    })

    it('a change to the picked team reads the list again without scrolling', async () => {
      const w = await open()
      m.removeTeamMember.mockReturnValue(changeRequest(null))
      await w.get('[data-team="t1"]').trigger('click')
      await flushPromises()
      expect(scrolled).toHaveLength(1)
      await w.get('[data-testid="team-member-remove-u2"]').trigger('click')
      await flushPromises()
      expect(m.listTeams).toHaveBeenCalledTimes(2)
      expect(scrolled).toHaveLength(1)
    })

    it('a short team panel gets just enough empty room under it for its title line to reach the top (768px high window)', async () => {
      const w = await open()
      // jsdom lays nothing out: give the shell's scroll area (a 768px window less the app's top bar) and the
      // boxes their sizes. The list panel ends at 620; the screen content ends where the team panel ends.
      // A wide window: the shell's box really scrolls (its content is taller than the box).
      const area = w.element as HTMLElement
      area.style.overflowY = 'auto'
      area.style.paddingBottom = '48px'
      Object.defineProperty(area, 'clientHeight', { configurable: true, value: 700 })
      Object.defineProperty(area, 'scrollHeight', { configurable: true, value: 1400 })
      const tail = () => {
        const el = w.find('[data-testid="team-detail-tail"]')
        return el.exists() ? parseFloat((el.element as HTMLElement).style.height) : 0
      }
      const panelHeight: Record<string, number> = { 디자인팀: 900, QA팀: 260 } // QA팀: no people, no workspaces
      const box = (top: number, bottom: number) => ({ top, bottom, left: 0, right: 0, x: 0, y: top, width: 0, height: bottom - top, toJSON: () => ({}) }) as DOMRect
      const rects = vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
        const name = w.find('[data-testid="team-detail-name"]')
        const panelBottom = 620 + (name.exists() ? panelHeight[name.text()] : 0)
        if (this.matches('[data-panel="team-detail"]')) return box(620, panelBottom)
        if (this === area.lastElementChild) return box(0, panelBottom + tail())
        return box(0, 0)
      })
      try {
        await w.get('[data-team="t2"]').trigger('click')
        await flushPromises()
        const panel = w.get('[data-panel="team-detail"]').element as HTMLElement
        const margin = 16 // scroll-margin-top: calc(16px + var(--team-cover)); no top bar over the shell's box
        // 700 visible, less the title's margin, less panel 260 + bottom padding 48 already under the panel's top
        expect(tail()).toBe(700 - margin - (260 + 48))
        expect(panel.style.getPropertyValue('--team-cover')).toBe('0px')
        expect(w.get('[data-testid="team-detail-tail"]').attributes('aria-hidden')).toBe('true')
        expect(scrolled).toHaveLength(1)
        expect(scrolled[0].el).toBe(panel)
        // people and added workspaces are still shown in the short panel
        expect(w.find('[data-testid="team-members-empty"]').exists()).toBe(true)
        expect(w.find('[data-testid="team-workspaces-empty"]').exists()).toBe(true)

        await w.get('[data-team="t1"]').trigger('click') // a panel taller than the screen needs no room
        await flushPromises()
        expect(w.find('[data-testid="team-detail-tail"]').exists()).toBe(false)
        expect(w.findAll('[data-card="team-members"] [data-member]')).toHaveLength(2)
        expect(w.findAll('[data-card="team-workspaces"] [data-workspace]')).toHaveLength(2)

        await w.get('[data-team="t2"]').trigger('click') // the same room again, not added up
        await flushPromises()
        expect(tail()).toBe(700 - margin - (260 + 48))
        expect(scrolled).toHaveLength(3)
      } finally {
        rects.mockRestore()
      }
    })

    // v02test.0090 F90-47 (review) — a wide window whose shell content fits the shell's box exactly or within
    // 1px: nothing overflows yet, but the box is held by App.vue's clipping route box, so it is still the
    // scroll area. The room is measured from the box (700), never from the window less the top bar.
    it.each([0, 1])('a wide window whose content fits the box to %ipx still measures the room from the box', async (over) => {
      const w = await open()
      const area = w.element as HTMLElement
      area.style.overflowY = 'auto'
      area.style.paddingBottom = '48px'
      const route = area.parentElement as HTMLElement // stands for .gui-route-content: overflow hidden above 1120px
      route.style.overflowY = 'hidden'
      Object.defineProperty(area, 'clientHeight', { configurable: true, value: 700 })
      Object.defineProperty(area, 'scrollHeight', { configurable: true, value: 700 + over })
      const bar = document.createElement('header') // a stuck top bar must not count over the shell's box
      bar.className = 'gui-topbar'
      bar.style.position = 'sticky'
      document.body.appendChild(bar)
      const tail = () => {
        const el = w.find('[data-testid="team-detail-tail"]')
        return el.exists() ? parseFloat((el.element as HTMLElement).style.height) : 0
      }
      const panelHeight: Record<string, number> = { 디자인팀: 900, QA팀: 260 }
      const box = (top: number, bottom: number) => ({ top, bottom, left: 0, right: 0, x: 0, y: top, width: 0, height: bottom - top, toJSON: () => ({}) }) as DOMRect
      // panel top 392 + QA팀 260 = 652 = 700 less padding 48: the content ends exactly at the box's inner bottom
      const rects = vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
        const name = w.find('[data-testid="team-detail-name"]')
        const panelBottom = 392 + (name.exists() ? panelHeight[name.text()] : 0)
        if (this.matches('.gui-topbar')) return box(0, 84)
        if (this.matches('[data-panel="team-detail"]')) return box(392, panelBottom)
        if (this === area) return box(0, 700)
        if (this === area.lastElementChild) return box(0, panelBottom + tail())
        return box(0, 0)
      })
      try {
        await w.get('[data-team="t2"]').trigger('click')
        await flushPromises()
        const panel = w.get('[data-panel="team-detail"]').element as HTMLElement
        expect(panel.style.getPropertyValue('--team-cover')).toBe('0px')
        // 700 visible, less 16 above the title, less panel 260 + padding 48 (not 768 − 84 − 16 − 308 from the window)
        expect(tail()).toBe(700 - 16 - (260 + 48))
        await w.get('[data-team="t2"]').trigger('click') // the same room again, not added up
        await flushPromises()
        expect(tail()).toBe(700 - 16 - (260 + 48))
        window.dispatchEvent(new Event('resize'))
        await flushPromises()
        expect(tail()).toBe(700 - 16 - (260 + 48))
        expect(panel.style.getPropertyValue('--team-cover')).toBe('0px')
        expect(scrolled).toHaveLength(2)
      } finally {
        rects.mockRestore()
        bar.remove()
      }
    })

    // v02test.0090 F90-47 — a window 1120px wide or less: the window scrolls (the top bar stuck over its top)
    // while the shell's box keeps overflow-y: auto but only grows with its content.
    describe('when the window scrolls (1120px wide or less)', () => {
      const box = (top: number, bottom: number) => ({ top, bottom, left: 0, right: 0, x: 0, y: top, width: 0, height: bottom - top, toJSON: () => ({}) }) as DOMRect
      const panelHeight: Record<string, number> = { 디자인팀: 900, QA팀: 260 }
      let bar: HTMLElement
      let restoreRects: (() => void) | null = null
      beforeEach(() => {
        bar = document.createElement('header')
        bar.className = 'gui-topbar'
        bar.style.position = 'sticky'
        document.body.appendChild(bar)
      })
      afterEach(() => {
        restoreRects?.()
        restoreRects = null
        bar.remove()
      })

      /** The shell (padding 40) grows with its content: panel top 620 in a 768px high window, bar 84 high. */
      async function openGrowing() {
        const w = await open()
        const area = w.element as HTMLElement
        area.style.overflowY = 'auto' // the computed value stays auto at this width
        area.style.paddingBottom = '40px'
        const tail = () => {
          const el = w.find('[data-testid="team-detail-tail"]')
          return el.exists() ? parseFloat((el.element as HTMLElement).style.height) : 0
        }
        const rects = vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
          const name = w.find('[data-testid="team-detail-name"]')
          const panelBottom = 620 + (name.exists() ? panelHeight[name.text()] : 0)
          if (this.matches('.gui-topbar')) return box(0, 84)
          if (this.matches('[data-panel="team-detail"]')) return box(620, panelBottom)
          if (this === area.lastElementChild) return box(0, panelBottom + tail())
          if (this === area) return box(0, panelBottom + tail() + 40)
          return box(0, 0)
        })
        restoreRects = () => rects.mockRestore()
        return { w, area, tail }
      }

      it('passes over the box that does not scroll: the title line stops 16 below the top bar, with just enough room under a short panel', async () => {
        expect(window.innerHeight).toBe(768)
        const { w, tail } = await openGrowing()
        await w.get('[data-team="t2"]').trigger('click')
        await flushPromises()
        const panel = w.get('[data-panel="team-detail"]').element as HTMLElement
        // the bar's height measured from the screen goes into the panel's scroll-margin-top
        expect(panel.style.getPropertyValue('--team-cover')).toBe('84px')
        // 768 window less the bar 84, less 16 above the title, less panel 260 + shell padding 40 under its top
        expect(tail()).toBe(768 - 84 - 16 - (260 + 40))
        expect(scrolled).toHaveLength(1)
        expect(scrolled[0].el).toBe(panel)
        expect(scrolled[0].options).toEqual({ block: 'start', behavior: 'smooth' })

        await w.get('[data-team="t2"]').trigger('click') // the same team again: the room does not add up
        await flushPromises()
        expect(tail()).toBe(768 - 84 - 16 - (260 + 40))

        await w.get('[data-team="t1"]').trigger('click') // tall enough: no room at all
        await flushPromises()
        expect(w.find('[data-testid="team-detail-tail"]').exists()).toBe(false)
        expect(scrolled).toHaveLength(3)
      })

      // theme.css sets `body { overflow: auto }` at 1120px or less. A browser hands that to the window, so
      // the body must not be taken for the box that scrolls (it was: the title line went under the top bar).
      it('a body set to scroll is the window scrolling, not a box of its own: the top bar still counts', async () => {
        const { w, area, tail } = await openGrowing()
        const body = document.body
        body.appendChild(area) // under the real body, as in the app
        body.style.overflowY = 'auto'
        Object.defineProperty(body, 'clientHeight', { configurable: true, value: 768 })
        Object.defineProperty(body, 'scrollHeight', { configurable: true, value: 2000 })
        try {
          await w.get('[data-team="t2"]').trigger('click')
          await flushPromises()
          const panel = w.get('[data-panel="team-detail"]').element as HTMLElement
          expect(panel.style.getPropertyValue('--team-cover')).toBe('84px')
          expect(tail()).toBe(768 - 84 - 16 - (260 + 40))
        } finally {
          body.style.overflowY = ''
          delete (body as unknown as Record<string, unknown>).clientHeight
          delete (body as unknown as Record<string, unknown>).scrollHeight
        }
      })

      it('a top bar that is not stuck to the window covers nothing', async () => {
        bar.style.position = 'static'
        const { w, tail } = await openGrowing()
        await w.get('[data-team="t2"]').trigger('click')
        await flushPromises()
        expect((w.get('[data-panel="team-detail"]').element as HTMLElement).style.getPropertyValue('--team-cover')).toBe('0px')
        expect(tail()).toBe(768 - 16 - (260 + 40))
      })

      it('crossing 1120px measures the room again for the new scroll area, without scrolling', async () => {
        const { w, area, tail } = await openGrowing()
        await w.get('[data-team="t2"]').trigger('click')
        await flushPromises()
        expect(tail()).toBe(768 - 84 - 16 - (260 + 40))
        expect(scrolled).toHaveLength(1)

        // wider than 1120: the shell's box is pinned to 700 and really scrolls
        Object.defineProperty(area, 'clientHeight', { configurable: true, value: 700 })
        Object.defineProperty(area, 'scrollHeight', { configurable: true, value: 1400 })
        window.dispatchEvent(new Event('resize'))
        await flushPromises()
        const panel = w.get('[data-panel="team-detail"]').element as HTMLElement
        expect(panel.style.getPropertyValue('--team-cover')).toBe('0px')
        expect(tail()).toBe(700 - 16 - (260 + 40))

        // back to 1120 or less: the box grows with its content again
        Object.defineProperty(area, 'clientHeight', { configurable: true, value: 0 })
        Object.defineProperty(area, 'scrollHeight', { configurable: true, value: 0 })
        window.dispatchEvent(new Event('resize'))
        await flushPromises()
        expect(panel.style.getPropertyValue('--team-cover')).toBe('84px')
        expect(tail()).toBe(768 - 84 - 16 - (260 + 40))
        expect(scrolled).toHaveLength(1) // resizing never scrolls
      })

      it('the panel keeps 16px plus the top bar above its title line in the scoped style', () => {
        const source = readFileSync(resolve(__dirname, '../../../src/features/settings/views/TeamsView.vue'), 'utf8')
        const style = source.slice(source.indexOf('<style scoped>')).replace(/\/\*[\s\S]*?\*\//g, '')
        expect(style).toMatch(/\.team-detail\s*\{[^}]*scroll-margin-top:\s*calc\(16px \+ var\(--team-cover, 0px\)\);/)
      })
    })

    it('on a narrow window the table adds its sideways scrollbar to the 8-row height', async () => {
      const w = await open()
      const table = w.get('[data-testid="teams-table"]').element as HTMLElement
      Object.defineProperty(table, 'offsetHeight', { configurable: true, value: 521 })
      Object.defineProperty(table, 'clientHeight', { configurable: true, value: 504 })
      Object.defineProperty(table, 'clientTop', { configurable: true, value: 1 })
      window.dispatchEvent(new Event('resize'))
      await flushPromises()
      expect(table.style.getPropertyValue('--teams-bar')).toBe('15px')
    })

    it('a long list of workspaces or roles stays on one line with the whole text as its title', async () => {
      const w = await open()
      for (const id of ['team-workspaces', 'team-roles']) {
        const cell = w.get(`[data-team="t1"] [data-testid="${id}"]`)
        expect(cell.classes()).toContain('team-line')
        expect(cell.attributes('title')).toBe(cell.text())
      }
    })

    it('the list panel lifts the settings-wide 600px first-panel height; the table stops at 8 rows with the head kept on top', async () => {
      const w = await open()
      expect(w.get('[data-panel="teams"]').attributes('style')).toMatch(/min-height:\s*0(px)?\s*;?/)
      expect(w.get('[data-testid="teams-table"]').classes()).toContain('teams-table')
      // jsdom draws no stylesheet, so check the screen's own scoped style.
      const source = readFileSync(resolve(__dirname, '../../../src/features/settings/views/TeamsView.vue'), 'utf8')
      const style = source.slice(source.indexOf('<style scoped>')).replace(/\/\*[\s\S]*?\*\//g, '')
      expect(style).toMatch(/\.teams-table\s*\{[^}]*max-height:\s*calc\(2px \+ 40px \+ 8 \* 58px \+ var\(--teams-bar, 0px\)\);[^}]*overflow-y:\s*auto;/)
      expect(style).toMatch(/\.teams-table > \.fgs-dtr\.head\s*\{[^}]*position:\s*sticky;[^}]*top:\s*0;[^}]*height:\s*40px;/)
      expect(style).toMatch(/\.teams-table > \.fgs-dtr\.row\s*\{[^}]*height:\s*58px;/)
      expect(style).toMatch(/\.team-line\s*\{[^}]*overflow:\s*hidden;[^}]*text-overflow:\s*ellipsis;[^}]*white-space:\s*nowrap;/)
      // the shared rule stays as it is for the other settings screens
      const settingsCss = readFileSync(resolve(__dirname, '../../../src/features/settings/settings.css'), 'utf8')
      expect(settingsCss).toContain('.fgs-content > .fgs-panel:first-child { min-height: 600px; }')
    })
  })
})

// ── 설정 › 프로젝트 › 멤버 ──────────────────────────────────────────────────────
describe('설정 › 프로젝트 › 멤버', () => {
  const REVIEWER_TO_DEVELOPER: ChangeImpactRow = {
    user_id: 'u2', project_id: 'p1', before: 'role_reviewer', after: 'role_developer',
    gained: ['project.document.update'], lost: ['project.document.approve'],
  }

  function serveMembers() {
    m.listProjectMembers.mockResolvedValue([{ user_id: 'u2', project_id: 'p1', role_id: 'role_reviewer', username: '이두리', email: 'lee@x' }] as never)
    m.listProjectTeamRoles.mockResolvedValue([{ team_id: 't1', name: '디자인팀', is_active: 1, role_id: 'role_developer' }])
    m.getProjectMemberCandidates.mockResolvedValue({ users: [{ user_id: 'u3', username: '박세나', role: 'member' }], teams: [{ team_id: 't2', name: 'QA팀' }] })
  }

  it('a project administrator sees the people and teams with their roles and can change them', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, MEMBER_ACTIONS))
    serveMembers()
    const w = await mountView(ProjectMembersView, { project: PROJECT })
    expect(m.listProjectMembers).toHaveBeenCalledWith('p1')
    expect(w.findAll('[data-member-row]').map((r) => r.attributes('data-member-row'))).toEqual(['team:t1', 'user:u2'])
    expect((w.get('[data-testid="role-user:u2"]').element as HTMLSelectElement).value).toBe('role_reviewer')
    expect((w.get('[data-testid="role-team:t1"]').element as HTMLSelectElement).value).toBe('role_developer')
    expect(w.find('[data-testid="members-disabled-reason"]').exists()).toBe(false)
    expect(w.get('[data-testid="member-add-user"]').attributes('disabled')).toBeUndefined()
  })

  it('previews "리뷰어 → 개발자 (승인 권한 없어짐)" and applies with the preview\'s revision only on 적용', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, MEMBER_ACTIONS))
    serveMembers()
    const change = changeRequest(null, [REVIEWER_TO_DEVELOPER])
    m.assignProjectUserRole.mockReturnValue(change)
    const w = await mountView(ProjectMembersView, { project: PROJECT })
    await w.get('[data-testid="role-user:u2"]').setValue('role_developer')
    await flushPromises()
    expect(m.assignProjectUserRole).toHaveBeenCalledWith('p1', 'u2', 'role_developer')
    const row = w.get('[data-testid="impact-row"]')
    expect(row.get('[data-testid="impact-role"]').text()).toBe('리뷰어 → 개발자')
    expect(row.get('[data-testid="impact-lost"]').text()).toContain('승인')
    expect(row.get('[data-testid="impact-gained"]').text()).toContain('편집')
    expect(change.mock.calls).toEqual([[{ preview: true }]])

    await w.get('[data-testid="impact-apply"]').trigger('click')
    await flushPromises()
    expect(change.mock.calls).toEqual([[{ preview: true }], [{ revision: 5 }]])
    expect(m.listProjectMembers).toHaveBeenCalledTimes(2) // read again after the change
  })

  it('409 "someone changed it first" re-reads the preview and says so; nothing was applied silently', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, MEMBER_ACTIONS))
    serveMembers()
    let previews = 0
    const change = vi.fn(async (mode: ChangeMode) => {
      if ('preview' in mode) {
        previews += 1
        return { revision: previews === 1 ? 5 : 8, impact: [REVIEWER_TO_DEVELOPER] }
      }
      if (mode.revision === 5) throw new SettingsRequestError('다른 사람이 먼저 바꿨습니다. 새로 불러옵니다.', 'revision_conflict', 409)
      return { revision: 9, result: null }
    })
    m.assignProjectUserRole.mockReturnValue(change)
    const w = await mountView(ProjectMembersView, { project: PROJECT })
    await w.get('[data-testid="role-user:u2"]').setValue('role_developer')
    await flushPromises()
    await w.get('[data-testid="impact-apply"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="impact-refreshed"]').exists()).toBe(true)
    expect(w.find('[data-testid="impact-error"]').exists()).toBe(false)
    expect(change.mock.calls.filter(([mode]) => !('preview' in mode))).toEqual([[{ revision: 5 }]])
    await w.get('[data-testid="impact-apply"]').trigger('click')
    await flushPromises()
    expect(change.mock.calls.at(-1)).toEqual([{ revision: 8 }])
  })

  it('the last project administrator: the server\'s 409 reason stays in the dialog', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, MEMBER_ACTIONS))
    serveMembers()
    const change = vi.fn(async (mode: ChangeMode) => {
      if ('preview' in mode) return { revision: 5, impact: [REVIEWER_TO_DEVELOPER] }
      throw new SettingsRequestError('마지막 프로젝트 관리자는 빼거나 낮출 수 없습니다.', 'last_project_admin', 409)
    })
    m.revokeProjectUserRole.mockReturnValue(change)
    const w = await mountView(ProjectMembersView, { project: PROJECT })
    await w.get('[data-testid="remove-user:u2"]').trigger('click')
    await flushPromises()
    await w.get('[data-testid="impact-apply"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-testid="impact-error"]').text()).toBe('마지막 프로젝트 관리자는 빼거나 낮출 수 없습니다.')
  })

  it('someone who may read but not manage sees the list with the controls off and the server\'s reason', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, ['project.member.read']))
    serveMembers()
    const w = await mountView(ProjectMembersView, { project: PROJECT })
    expect(w.findAll('[data-member-row]')).toHaveLength(2)
    expect(w.get('[data-testid="members-disabled-reason"]').text()).toContain('역할로는 할 수 없습니다')
    expect(w.get('[data-testid="member-add-user"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-testid="member-add-team"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-testid="role-user:u2"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-testid="remove-user:u2"]').attributes('disabled')).toBeDefined()
    expect(m.getProjectMemberCandidates).not.toHaveBeenCalled() // only a manager may read the candidates
  })

  it('someone without project.member.read gets no list and no request', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, []))
    const w = await mountView(ProjectMembersView, { project: PROJECT })
    expect(w.find('[data-testid="members-no-access"]').exists()).toBe(true)
    expect(m.listProjectMembers).not.toHaveBeenCalled()
    expect(m.listProjectTeamRoles).not.toHaveBeenCalled()
  })

  it('adds a person from the workspace members with a role', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, MEMBER_ACTIONS))
    serveMembers()
    const add = changeRequest(null)
    m.assignProjectUserRole.mockReturnValue(add)
    const w = await mountView(ProjectMembersView, { project: PROJECT })
    await w.get('[data-testid="member-add-user"]').trigger('click')
    expect(w.findAll('[data-testid="member-pick"] option').map((o) => o.text())).toContain('박세나')
    await w.get('[data-testid="member-pick"]').setValue('u3')
    await w.get('[data-testid="member-add-confirm"]').trigger('click')
    await flushPromises()
    expect(m.assignProjectUserRole).toHaveBeenCalledWith('p1', 'u3', 'role_developer')
    expect(add.mock.calls).toEqual([[{ preview: true }], [{ revision: 5 }]])
  })

  it('C-3: without project.member.manage the rows are static (no hover / pointer) and every control is really disabled', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, ['project.member.read']))
    serveMembers()
    const w = await mountView(ProjectMembersView, { project: PROJECT })
    const rows = w.findAll('[data-member-row]')
    expect(rows).toHaveLength(2)
    for (const row of rows) expect(row.classes()).toContain('static')
    for (const key of ['team:t1', 'user:u2']) {
      expect(w.get(`[data-testid="role-${key}"]`).attributes('disabled')).toBeDefined()
      expect(w.get(`[data-testid="remove-${key}"]`).attributes('disabled')).toBeDefined()
    }
  })

  it('C-3: the row hover highlight never applies to a static (read-only) row', () => {
    // jsdom cannot hover, so check the stylesheet: every .fgs-dtr.row :hover rule must skip .static.
    const settingsCss = readFileSync(resolve(__dirname, '../../../src/features/settings/settings.css'), 'utf8')
    const hoverSelectors = settingsCss
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .split('}')
      .map((rule) => rule.split('{')[0])
      .flatMap((sel) => sel.split(','))
      .map((sel) => sel.trim())
      .filter((sel) => sel.startsWith('.fgs-dtr') && sel.includes(':hover'))
    expect(hoverSelectors).toEqual(['.fgs-dtr.row:where(:not(.static)):hover'])
  })

  it('C-3: a manager\'s rows stay interactive; a disabled account\'s row is dimmed with the workspace table\'s class', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, MEMBER_ACTIONS))
    serveMembers()
    m.listProjectMembers.mockResolvedValue([
      { user_id: 'u2', project_id: 'p1', role_id: 'role_reviewer', username: '이두리', email: 'lee@x', is_active: 1 },
      { user_id: 'u4', project_id: 'p1', role_id: 'role_viewer', username: '최하늘', email: null, is_active: 0 },
    ] as never)
    const w = await mountView(ProjectMembersView, { project: PROJECT })
    const active = w.get('[data-member-row="user:u2"]')
    expect(active.classes()).not.toContain('static')
    expect(active.classes()).not.toContain('dim')
    expect(w.get('[data-member-row="user:u4"]').classes()).toContain('dim')
    expect(w.get('[data-testid="role-user:u2"]').attributes('disabled')).toBeUndefined()
  })

  it('C-4: the role picker offers the four fixed roles only (no Manager / Worker)', async () => {
    await serveLists(['workspace.view'], block(MEMBER_ACTIONS, MEMBER_ACTIONS))
    serveMembers()
    const w = await mountView(ProjectMembersView, { project: PROJECT })
    const values = w.findAll('[data-testid="role-user:u2"] option').map((o) => (o.element as HTMLOptionElement).value)
    expect(values).toEqual(['role_admin', 'role_developer', 'role_reviewer', 'role_viewer'])
  })
})

// ── 관리 › 워크스페이스 설정 ───────────────────────────────────────────────────────
describe('관리 › 워크스페이스 설정 (one workspace)', () => {
  const DETAIL = {
    workspace_id: 'w1', name: 'WS 1', status: 'active', is_default: true, member_count: 0, project_count: 0, ai_policy_mode: 'off', owner: null,
    my_role: 'admin', can_manage: true, can_admin: false, capabilities: block(WORKSPACE_ACTIONS, WORKSPACE_ACTIONS),
    members: [], projects: [], active_project_count: 0,
    access: { defaults: { owner: 'admin', admin: 'admin', member: 'dev' }, exceptions: [] },
    policy: { ai_mode: 'off', allowlist: [], project_create: 'members' },
  }

  it('C-1: 팀 stays listed next to 워크스페이스 설정 when the settings screen is opened', async () => {
    await serveLists(WORKSPACE_ACTIONS, block(MEMBER_ACTIONS, MEMBER_ACTIONS))
    m.getWorkspace.mockResolvedValue(DETAIL as never)
    m.listWorkspaceTeams.mockResolvedValue([] as never) // the screen reads the workspace's teams when it opens
    const w = await mountView(WorkspaceDetailView, { workspaceId: 'w1' })
    const keys = w.findAll('[data-subnav]').map((item) => item.attributes('data-subnav'))
    expect(keys).toEqual(expect.arrayContaining(['teams', 'workspace', 'members', 'projects']))
    expect(w.get('[data-subnav="workspace"]').attributes('aria-current')).toBe('page')
    expect(w.get('[data-subnav="teams"]').attributes('href')).toBe('/app/settings/manage/teams')
  })
})

// ── 내 설정 › 계정: 내가 속한 팀 · 프로젝트 · 역할 ─────────────────────────────────
describe('내 설정 › 계정 › 내 팀 · 프로젝트 · 역할', () => {
  const projectCaps: CapabilityBlock = {
    role: 'role_developer',
    sources: [{ kind: 'direct', role: 'role_reviewer' }, { kind: 'team', team_id: 't1', name: '디자인팀', role: 'role_developer' }],
    actions: {
      'project.document.update': { allowed: true },
      'project.run': { allowed: true },
      'project.document.approve': { allowed: false, reason: 'role_limit', minimum_role: 'role_reviewer' },
    },
  }

  it('shows the teams, the final role, where it came from and what the server allows', async () => {
    setCurrentUser({
      ...ME,
      teams: [{ team_id: 't1', name: '디자인팀', workspace_id: 'w1' }],
      projects: [{ project_id: 'p1', role: 'role_developer', sources: ['direct', 'team'], grants: { direct: 'role_reviewer', team: 'role_developer' } }],
    })
    await serveLists(['workspace.view'], projectCaps)
    const w = await mountView(MyAccessSection)
    expect(w.get('[data-my-team="t1"]').text()).toContain('디자인팀')
    expect(w.get('[data-my-team="t1"]').text()).toContain('WS 1')
    const row = w.get('[data-my-project="p1"]')
    expect(row.text()).toContain('P1')
    expect(row.get('[data-testid="my-project-role"]').text()).toBe('개발자')
    expect(row.get('[data-testid="my-project-source"]').text()).toContain('직접: 리뷰어')
    expect(row.get('[data-testid="my-project-source"]').text()).toContain('팀: 개발자')
    expect(row.get('[data-testid="my-project-source"]').text()).toContain('디자인팀')
    const actions = row.get('[data-testid="my-project-actions"]').text()
    expect(actions).toContain('편집')
    expect(actions).toContain('실행')
    expect(actions).not.toContain('승인') // the server marked approve refused
  })

  it('reads the project and workspace lists only when the person has a team or a project role', async () => {
    setCurrentUser({ ...ME, teams: [], projects: [] })
    const w = await mountView(MyAccessSection)
    expect(m.listWorkspaces).not.toHaveBeenCalled()
    expect(m.listAllProjects).not.toHaveBeenCalled()
    expect(w.get('[data-testid="my-teams-empty"]').exists()).toBe(true)
    expect(w.get('[data-testid="my-projects-empty"]').exists()).toBe(true)
  })

  it('draws nothing on an older server (no capabilities)', async () => {
    setCurrentUser({ username: 'kim', email: null, isAdmin: false })
    const w = await mountView(MyAccessSection)
    expect(w.find('[data-card="my-access"]').exists()).toBe(false)
    expect(m.listWorkspaces).not.toHaveBeenCalled()
  })
})

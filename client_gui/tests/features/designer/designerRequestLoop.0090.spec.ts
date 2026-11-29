import { mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

// flowgate.v02test.0090 F90-28 (0054-T): a system administrator on /app/designer sent /auth/me, ui-settings and
// workspaces over and over (211 requests in 10 s). The loop: every request that is not a permission read starts a
// permission refresh round (/auth/me again, and /api/v1/workspaces when that list was read); the re-read /auth/me was
// published as a NEW user object even when nothing changed; DesignerTaskbar watched that object and read
// /api/v1/me/ui-settings again — which is a request, so it started the next round.
//
// Only the transport is replaced: like shared/api.ts, every request reports itself leaving (reportRequestLeaving)
// and its answer comes back 5 ms later. The capability store, currentUser and the taskbar are the real ones. The
// workspace list is read once up front, as ProjectDialog (mounted by App.vue for every role) does.
// Answer shapes follow the server (auth_api.me, rbac/capabilities.py system/workspace).

const net = vi.hoisted(() => ({
  answers: new Map<string, unknown>(),
  calls: [] as string[],
}))

vi.mock('@shared/api', async (importOriginal) => {
  const real = await importOriginal<typeof import('@shared/api')>()
  const { reportRequestLeaving } = await import('@shared/permissions/requestSignal')
  return {
    ...real,
    getRequest: vi.fn((path: string) => {
      const clean = String(path).split('?')[0] ?? String(path)
      net.calls.push(clean)
      reportRequestLeaving(clean)
      return new Promise((resolve, reject) => {
        setTimeout(() => {
          const key = [...net.answers.keys()].find((k) => clean.endsWith(k))
          if (key === undefined) reject(new Error(`no answer for ${clean}`))
          else resolve({ data: net.answers.get(key) })
        }, 5)
      })
    }),
  }
})

import i18n from '@shared/i18n'
import { getRequest } from '@shared/api'
import { registerAppMessages } from '@/app/i18n'
import DesignerTaskbar from '@/features/designer/shell/DesignerTaskbar.vue'
import { modelessStyle } from '@/core/overlay/modelessRegistry'
import { loadCurrentUser, setCurrentUser, useCurrentUser } from '@/core/auth/currentUser'
import { ensureWorkspaceCapabilityList, newProjectDecision, systemCan } from '@shared/permissions/capabilities'
import { SYSTEM_ACTIONS, WORKSPACE_ACTIONS, resetCapabilities, wireBlock } from '../../helpers/capabilities'

registerAppMessages(i18n)

type Role = 'system_admin' | 'project_manager' | 'viewer'

const refusedAll = (actions: readonly string[], reason: string) =>
  Object.fromEntries(actions.map((a) => [a, { reason }]))

function meFor(role: Role, systemRefused: Record<string, { reason: string }> = {}) {
  const admin = role === 'system_admin'
  const projectRole = role === 'project_manager' ? 'role_project_manager' : 'role_viewer'
  return {
    username: admin ? 'admin' : role === 'project_manager' ? 'pm1128' : 'viewer1128',
    email: null,
    is_admin: admin,
    // The server sends the system block to every role (role null and every action refused for a non-admin).
    capabilities: admin
      ? wireBlock(SYSTEM_ACTIONS, 'system_admin', systemRefused)
      : wireBlock(SYSTEM_ACTIONS, null, refusedAll(SYSTEM_ACTIONS, 'system_admin_only')),
    teams: [],
    projects: admin
      ? [{ project_id: 'opa1128', role: 'role_project_manager', sources: ['system_admin'], grants: {} }]
      : [{ project_id: 'opa1128', role: projectRole, sources: ['direct'], grants: { direct: projectRole } }],
  }
}

function workspacesFor(role: Role) {
  const admin = role === 'system_admin'
  const refused = admin ? {} : { 'workspace.project.create': { reason: 'role_limit' } }
  return {
    workspaces: [{
      workspace_id: 'ws_default',
      is_default: true,
      capabilities: wireBlock(WORKSPACE_ACTIONS, admin ? 'admin' : 'member', refused),
    }],
  }
}

function answerAs(role: Role) {
  net.answers.set('/auth/me', meFor(role))
  net.answers.set('/api/v1/workspaces', workspacesFor(role))
  net.answers.set('/me/ui-settings', { settings: { designer_taskbar_style: 'modern' } })
}

const count = (suffix: string) => net.calls.filter((p) => p.endsWith(suffix)).length
const counts = () => ({ me: count('/auth/me'), uiSettings: count('/me/ui-settings'), workspaces: count('/api/v1/workspaces') })
const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms))

const mounted: VueWrapper[] = []
function mountTaskbar() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: { template: '<div />' } }] })
  const wrapper = mount(DesignerTaskbar, { global: { plugins: [i18n, router] }, attachTo: document.body })
  mounted.push(wrapper)
  return wrapper
}

/** Bootstrap like the app: /auth/me, the workspace list (ProjectDialog), then the designer taskbar. */
async function enterDesigner(role: Role) {
  answerAs(role)
  await loadCurrentUser()
  await ensureWorkspaceCapabilityList()
  const wrapper = mountTaskbar()
  return wrapper
}

beforeEach(() => {
  net.answers.clear()
  net.calls.length = 0
  setCurrentUser(null)
  resetCapabilities()
  i18n.global.locale.value = 'ko'
})

afterEach(() => {
  mounted.splice(0).forEach((w) => w.unmount())
  document.body.innerHTML = ''
  setCurrentUser(null)
  resetCapabilities()
  modelessStyle.value = 'flowgate'
})

describe('designer entry: no request loop for any role (0054-T)', () => {
  it.each<Role>(['system_admin', 'project_manager', 'viewer'])('%s: /auth/me, ui-settings and workspaces end at 1~2 each', async (role) => {
    const wrapper = await enterDesigner(role)
    const person = useCurrentUser().user.value

    // 1 s is ~200 answer round trips: a loop would have sent /auth/me hundreds of times by now.
    await wait(1000)
    const first = counts()
    await wait(500)
    const later = counts()
    console.log(`[0090-loop] role=${role} first=${JSON.stringify(first)} after+500ms=${JSON.stringify(later)}`)

    for (const value of Object.values(first)) {
      expect(value).toBeGreaterThanOrEqual(1)
      expect(value).toBeLessThanOrEqual(2)
    }
    expect(later).toEqual(first)

    // Screen behaviour stays as it was for each role.
    expect(wrapper.find('[data-test="designer-taskbar"]').exists()).toBe(true)
    expect(modelessStyle.value).toBe('modern')
    expect(useCurrentUser().user.value).toBe(person)
    expect(useCurrentUser().user.value?.username).toBe(meFor(role).username)
    expect(useCurrentUser().user.value?.isAdmin).toBe(role === 'system_admin')
    expect(systemCan('system.settings.manage')).toBe(role === 'system_admin')
    expect(newProjectDecision().allowed).toBe(role === 'system_admin')
  })
})

describe('a real change still lands at once (system administrator)', () => {
  it('a permission taken away is applied on the next request; the taskbar does not read again and nothing loops', async () => {
    await enterDesigner('system_admin')
    await wait(300)
    expect(systemCan('system.settings.manage')).toBe(true)
    const before = counts()

    net.answers.set('/auth/me', meFor('system_admin', { 'system.settings.manage': { reason: 'system_admin_only' } }))
    void Promise.resolve(getRequest('/api/v1/documents')).catch(() => undefined)
    await wait(300)
    expect(systemCan('system.settings.manage')).toBe(false)
    const after = counts()
    expect(after.uiSettings).toBe(before.uiSettings)
    expect(after.me - before.me).toBeLessThanOrEqual(2)
    await wait(300)
    expect(counts()).toEqual(after)
  })

  it('another person signing in reads the taskbar settings once more', async () => {
    await enterDesigner('system_admin')
    await wait(300)
    expect(count('/me/ui-settings')).toBe(1)
    net.answers.set('/me/ui-settings', { settings: { designer_taskbar_style: 'classic' } })
    setCurrentUser({ username: 'other', email: null, isAdmin: false })
    await wait(300)
    expect(count('/me/ui-settings')).toBe(2)
    expect(modelessStyle.value).toBe('classic')
  })
})

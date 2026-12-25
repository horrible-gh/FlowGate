import { onTestFinished, describe, expect, it } from 'vitest'
import { getRequest } from '@shared/api'
import { loadCurrentUser, setCurrentUser, useCurrentUser } from '@/core/auth/currentUser'
import { modelessStyle } from '@/core/overlay/modelessRegistry'
import DesignerTaskbar from '@/features/designer/shell/DesignerTaskbar.vue'
import { ensureWorkspaceCapabilityList, newProjectDecision, resetCapabilities, systemCan } from '@shared/permissions/capabilities'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { signedIn } from '@testkit/network/signedIn'
import {
  afterAnswerTime,
  meFor,
  serveTaskbarAs,
  serveTaskbarStyle,
  type TaskbarRole,
} from '@testkit/seed/features/designer/shell/taskbarServer'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'

// A system administrator on the Designer once sent /auth/me, the display settings and the workspace list over and over (211
// requests in 10 s). Every request that is not a permission read starts a permission refresh round; the /auth/me answer it reads again was
// published as a new person even when nothing had changed, the taskbar watched that and read the display settings again,
// which started the next round. The shared api layer runs for real here; every answer takes 5 ms of the fake clock.

const count = (suffix: string): number => apiFake.requests.filter((request) => request.path.endsWith(suffix)).length
const counts = () => ({ rounds: count('/api/v1/me/capabilities'), me: count('/auth/me'), uiSettings: count('/me/ui-settings'), workspaces: count('/api/v1/workspaces') })

/** Start the way the app does: /auth/me, the workspace list (the project dialog reads it for every role), then the taskbar. */
async function enterDesigner(role: TaskbarRole): Promise<{ clock: FakeClock; wrapper: Awaited<ReturnType<typeof mountApp>>['wrapper'] }> {
  const clock = fakeClock()
  onTestFinished(() => {
    setCurrentUser(null)
    resetCapabilities()
    modelessStyle.value = 'flowgate'
  })
  signedIn()
  serveTaskbarAs(role)
  const loaded = loadCurrentUser()
  await clock.advance(20)
  await loaded
  const listed = ensureWorkspaceCapabilityList()
  await clock.advance(20)
  await listed
  const { wrapper } = await mountApp(DesignerTaskbar, { route: '/' })
  return { clock, wrapper }
}

describe('the Designer entry sends no request loop for any role', () => {
  it.each<TaskbarRole>(['system_admin', 'project_manager', 'viewer'])('%s: /auth/me, the display settings, the workspace list and the permission round end at one or two reads each', async (role) => {
    const { clock, wrapper } = await enterDesigner(role)
    const person = useCurrentUser().user.value

    // One second is about 200 answer round trips: a loop would have sent the round hundreds of times by now.
    await clock.advance(1000)
    const first = counts()
    await clock.advance(500)
    const later = counts()

    for (const value of Object.values(first)) {
      expect(value).toBeGreaterThanOrEqual(1)
      expect(value).toBeLessThanOrEqual(2)
    }
    expect(later).toEqual(first)

    // The screen behaves for each role as it did.
    expect(wrapper.find('[data-test="designer-taskbar"]').exists()).toBe(true)
    expect(modelessStyle.value).toBe('modern')
    expect(useCurrentUser().user.value).toBe(person)
    expect(useCurrentUser().user.value?.username).toBe(meFor(role).username)
    expect(useCurrentUser().user.value?.isAdmin).toBe(role === 'system_admin')
    expect(systemCan('system.settings.manage')).toBe(role === 'system_admin')
    expect(newProjectDecision().allowed).toBe(role === 'system_admin')
  })
})

describe('a real change still lands at once for a system administrator', () => {
  it('applies a permission taken away on the next request, without a new settings read or a loop', async () => {
    const { clock } = await enterDesigner('system_admin')
    apiFake.on('GET /api/v1/documents', () => afterAnswerTime(apiFake.ok({})))
    await clock.advance(300)
    expect(systemCan('system.settings.manage')).toBe(true)
    const before = counts()

    serveTaskbarAs('system_admin', { 'system.settings.manage': { reason: 'system_admin_only' } })
    void getRequest('/api/v1/documents').catch(() => undefined)
    await clock.advance(300)
    expect(systemCan('system.settings.manage')).toBe(false)
    const after = counts()
    expect(after.uiSettings).toBe(before.uiSettings)
    expect(after.rounds - before.rounds).toBeGreaterThanOrEqual(1)
    expect(after.rounds - before.rounds).toBeLessThanOrEqual(2)
    expect(after.me).toBe(before.me)
    expect(after.workspaces).toBe(before.workspaces)
    await clock.advance(300)
    expect(counts()).toEqual(after)
  })

  it('reads the taskbar settings once more when another person signs in', async () => {
    const { clock } = await enterDesigner('system_admin')
    await clock.advance(300)
    expect(count('/me/ui-settings')).toBe(1)
    serveTaskbarStyle('classic')
    setCurrentUser({ username: 'other', email: null, isAdmin: false })
    await clock.advance(300)
    expect(count('/me/ui-settings')).toBe(2)
    expect(modelessStyle.value).toBe('classic')
  })
})

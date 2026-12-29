import { afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { locationFake } from '@testkit/browser/locationFake'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden, networkError, serverError } from '@testkit/network/httpErrors'
import { PASS_EVERY_MS } from '@shared/connectionGate'
import {
  ADMIN_ME,
  MEMBER_ME,
  PERMISSION_LIST_READS,
  advanceUntil,
  expectNoManagementDom,
  expectStartupLoadingOnly,
  locationPath,
  managementRequests,
  pageElement,
  requestLines,
  serveStartup,
  startApp,
  startAppHere,
  storeToken,
  unmountStartedApp,
  warmApp,
  watchFor,
  type StartScreen,
} from '@testkit/seed/app/appBootstrap'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// The real start of /app: src/app/main.ts runs as the browser runs it (token, /auth/me, router install, mount on #app).
// /auth/me is held until the test answers it, so "before the answer" is what a direct entry or a refresh really shows.

// The former /settings/system/projects stays here: redirected, then judged like the new address.
// The router loads the screen of the opened address before the overview takes its place, so each case names that screen too.
const LOADING_URLS: [url: string, screens: StartScreen[]][] = [
  ['/settings/system/agents', ['hub', 'agents']],
  ['/settings/project', ['hub', 'projectLayout']],
  ['/settings/system/projects', ['hub', 'projectLayout']],
  ['/settings/project/p1/paths', ['hub', 'projectLayout', 'projectPaths']],
  ['/settings/project/p1/git', ['hub', 'projectLayout', 'projectGit']],
]
// Manage > Users at its address and at the former one (redirected first) are checked on their own.
const USERS_URLS = ['/settings/manage/users', '/settings/system/users']

beforeAll(async () => {
  await warmApp()
  await import('@/features/settings/views/SettingsHubView.vue')
  // The largest screen of the cases: compiled here, a case only loads it.
  await import('@/features/settings/views/ProjectGitReadView.vue')
})

beforeEach(() => {
  storeToken()
})

afterEach(() => {
  unmountStartedApp()
})

describe('the start of /app shows a neutral loading state until /auth/me answers', () => {
  it.each(LOADING_URLS)('%s, answer without system actions, opens the overview with the access notice and sends no management request beyond menu permission reads', async (url, screens) => {
    const { me } = serveStartup()
    const router = await startApp(url, screens)
    expectStartupLoadingOnly(router, url)

    me.release(apiFake.ok(MEMBER_ME))
    await waitUntil(() => pageElement('.settings-hub') !== null)
    await settle()

    expect(router.currentRoute.value.fullPath).toBe('/settings')
    expect(locationPath()).toBe('/app/settings')
    expect(pageElement('[data-testid="app-startup-loading"]')).toBeNull()
    expect(pageElement('.gui-app-shell .settings-hub')).not.toBeNull()
    expect(pageElement('[data-testid="settings-access-notice"]')).not.toBeNull()
    expectNoManagementDom()
    expect(managementRequests().filter((line) => !PERMISSION_LIST_READS.includes(line))).toEqual([])
  })

  // Two separate checks. Before the answer: the loading state and GET /auth/me only. After the refusal: the overview with
  // the notice, the Users view was never mounted, and GET /system/users was never sent; the permission list reads of the
  // settings menu are allowed.
  it.each(USERS_URLS)('%s, answer without system actions, opens the overview with the access notice and never mounts the Users view', async (url) => {
    const { me } = serveStartup()
    const router = await startApp(url, ['hub'])
    expectStartupLoadingOnly(router, url)

    const usersView = watchFor('[data-panel="users"]')
    me.release(apiFake.ok(MEMBER_ME))
    await waitUntil(() => pageElement('.settings-hub') !== null)
    await settle()
    usersView.stop()

    expect(router.currentRoute.value.fullPath).toBe('/settings')
    expect(locationPath()).toBe('/app/settings')
    expect(pageElement('[data-testid="app-startup-loading"]')).toBeNull()
    expect(pageElement('.gui-app-shell .settings-hub')).not.toBeNull()
    expect(pageElement('[data-testid="settings-access-notice"]')).not.toBeNull()
    expect(usersView.seen()).toBe(false)
    expectNoManagementDom()
    expect(managementRequests().filter((line) => !PERMISSION_LIST_READS.includes(line))).toEqual([])
    expect(requestLines()).not.toContain('GET /api/v1/system/users')
  })

  it('keeps the requested URL outside /settings', async () => {
    const { me } = serveStartup()
    const router = await startApp('/projects?tab=x')
    expectStartupLoadingOnly(router, '/projects?tab=x')

    me.release(apiFake.ok(ADMIN_ME))
    await waitUntil(() => pageElement('.gui-app-shell') !== null)
    await settle()

    expect(router.currentRoute.value.fullPath).toBe('/projects?tab=x')
    expect(locationPath()).toBe('/app/projects?tab=x')
    expect(pageElement('[data-testid="app-startup-loading"]')).toBeNull()
  })
})

describe('a session still on an issued password goes back to the sign-in change step', () => {
  const FIRST_LOGIN_ME = { ...ADMIN_ME, first_login_required: true }
  const changeStep = (origin: string, next = '/app/projects?tab=x') =>
    `${origin}/login?password_change=required&next=${encodeURIComponent(next)}`
  const sent = (path: string) => apiFake.requests.filter((request) => request.method === 'GET' && request.path === path)

  // Manage > Users' "no two-step sign-in" filter lives in the hash: it comes back with the address after the change.
  it('a direct entry leaves for the change step with the requested address, hash included, as next and mounts no app', async () => {
    const origin = window.location.origin
    const { me } = serveStartup()
    const address = locationFake(`${origin}/app/settings/manage/users#2fa=none`)
    await startAppHere()
    expect(pageElement('#app [data-testid="app-startup-loading"]')).not.toBeNull()
    expect(requestLines()).toEqual(['GET /auth/me'])

    me.release(apiFake.ok(FIRST_LOGIN_ME))
    await waitUntil(() => address.navigations.length > 0)
    await settle()

    expect(address.navigations).toEqual([{ kind: 'replace', url: changeStep(origin, '/app/settings/manage/users#2fa=none') }])
    expect(pageElement('#app [data-testid="app-startup-loading"]')).not.toBeNull()
    expect(pageElement('.gui-app-shell')).toBeNull()
  })

  it('the background re-ask after an answer-less start leaves for the change step when the server answers it', async () => {
    const origin = window.location.origin
    const clock = fakeClock()
    const { me } = serveStartup()
    apiFake.on('GET /auth/connection-check', apiFake.ok({ ok: true }))
    let reachable = false
    apiFake.on('GET /auth/me', me.reply, () => (reachable ? apiFake.ok(FIRST_LOGIN_ME) : serverError()))
    const router = await startApp('/projects?tab=x')

    me.release(serverError())
    await advanceUntil(clock, () => pageElement('.gui-app-shell') !== null)
    expect(router.currentRoute.value.fullPath).toBe('/projects?tab=x')

    const address = locationFake(`${origin}/app/projects?tab=x`)
    reachable = true
    await advanceUntil(clock, () => address.navigations.length > 0)

    expect(address.navigations).toEqual([{ kind: 'replace', url: changeStep(origin) }])
  })

  it('a re-ask during connection recovery reaches the server although the recovery probe is refused', async () => {
    const origin = window.location.origin
    const clock = fakeClock()
    const { me } = serveStartup()
    let reachable = false
    apiFake.on('GET /auth/connection-check', () => (reachable ? forbidden('password_change_required') : networkError()))
    apiFake.on('GET /auth/me', me.reply, () => (reachable ? apiFake.ok(FIRST_LOGIN_ME) : networkError()))
    const router = await startApp('/projects?tab=x')

    me.release(networkError())
    await advanceUntil(clock, () => pageElement('.gui-app-shell') !== null)
    expect(router.currentRoute.value.fullPath).toBe('/projects?tab=x')
    await advanceUntil(clock, () => sent('/auth/connection-check').length > 0)

    const address = locationFake(`${origin}/app/projects?tab=x`)
    reachable = true
    const back = clock.now()
    const probesBefore = sent('/auth/connection-check').length
    await advanceUntil(clock, () => address.navigations.length > 0)

    expect(address.navigations).toEqual([{ kind: 'replace', url: changeStep(origin) }])
    // The probe stayed refused, and the page left before the gate could let a held GET through.
    expect(sent('/auth/connection-check').length).toBeGreaterThan(probesBefore)
    expect(clock.now() - back).toBeLessThan(PASS_EVERY_MS)
  })

  // Neither this test nor the open app asks anything once the re-asks ran out: the page has to leave by itself.
  it('after the re-asks ran out during a lost connection the page leaves by itself once the server is back', async () => {
    const origin = window.location.origin
    const clock = fakeClock()
    const { me } = serveStartup()
    let reachable = false
    apiFake.on('GET /auth/connection-check', () => (reachable ? forbidden('password_change_required') : networkError()))
    apiFake.on('GET /auth/me', me.reply, () => (reachable ? apiFake.ok(FIRST_LOGIN_ME) : networkError()))
    await startApp('/projects?tab=x')

    me.release(networkError())
    await advanceUntil(clock, () => pageElement('.gui-app-shell') !== null)
    // Five minutes away: the six re-asks are over.
    const opened = clock.now()
    await advanceUntil(clock, () => clock.now() - opened >= 300_000, 500, 301_000)

    const address = locationFake(`${origin}/app/projects?tab=x`)
    const before = apiFake.requests.length
    reachable = true
    const back = clock.now()
    await advanceUntil(clock, () => address.navigations.length > 0)

    expect(address.navigations).toEqual([{ kind: 'replace', url: changeStep(origin) }])
    expect(clock.now() - back).toBeLessThanOrEqual(PASS_EVERY_MS + 500)
    // Only /auth/me answers first_login_required here (the probe is refused, the rest is the startup server's).
    const answeredFirstLogin = apiFake.requests.slice(before).filter((request) => request.path === '/auth/me')
    expect(answeredFirstLogin.length).toBeGreaterThan(0)
  })

  // The gate stays open throughout: every ask got the server's 500, and no request is sent once the tries ran out.
  it('after the re-asks ran out on server errors the page leaves by itself once /auth/me answers', async () => {
    const origin = window.location.origin
    const clock = fakeClock()
    const { me } = serveStartup()
    let reachable = false
    apiFake.on('GET /auth/me', me.reply, () => (reachable ? apiFake.ok(FIRST_LOGIN_ME) : serverError()))
    await startApp('/projects?tab=x')

    me.release(serverError())
    await advanceUntil(clock, () => pageElement('.gui-app-shell') !== null)
    // The first ask and the six re-asks.
    await advanceUntil(clock, () => sent('/auth/me').length >= 7, 500, 120_000)
    expect(sent('/auth/connection-check')).toEqual([])

    const address = locationFake(`${origin}/app/projects?tab=x`)
    const before = sent('/auth/me').length
    reachable = true
    const back = clock.now()
    await advanceUntil(clock, () => address.navigations.length > 0)

    expect(address.navigations).toEqual([{ kind: 'replace', url: changeStep(origin) }])
    expect(sent('/auth/me').length).toBeGreaterThan(before)
    expect(clock.now() - back).toBeLessThanOrEqual(PASS_EVERY_MS + 500)
  })

  // Backstop: the first refusal worded password_change_required sends an open app on; any other 403 does not.
  it('an open app leaves for the change step on a password_change_required refusal after its re-asks ran out', async () => {
    const origin = window.location.origin
    const clock = fakeClock()
    const { me } = serveStartup()
    apiFake.on('GET /auth/me', me.reply, serverError())
    apiFake.on('GET /api/v1/me/backup-codes', forbidden('Not allowed'))
    apiFake.on('GET /api/v1/projects/p1/dashboard/summary', forbidden('password_change_required'))
    await startApp('/projects?tab=x')

    me.release(serverError())
    await advanceUntil(clock, () => pageElement('.gui-app-shell') !== null)
    // The first ask and the six re-asks.
    await advanceUntil(clock, () => sent('/auth/me').length >= 7, 500, 120_000)

    const address = locationFake(`${origin}/app/projects?tab=x`)
    // The started page's own api module (startApp loaded it after resetting the module registry).
    const { getRequest } = await import('@shared/api')
    await getRequest('/api/v1/me/backup-codes').catch(() => undefined)
    await settle()
    expect(address.navigations).toEqual([])

    await getRequest('/api/v1/projects/p1/dashboard/summary').catch(() => undefined)
    await settle()
    expect(address.navigations).toEqual([{ kind: 'replace', url: changeStep(origin) }])
  })
})

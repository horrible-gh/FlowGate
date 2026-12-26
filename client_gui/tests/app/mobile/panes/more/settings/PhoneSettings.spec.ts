import type { VueWrapper } from '@vue/test-utils'
import { afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import PhoneSettings from '@/app/mobile/panes/more/settings/PhoneSettings.vue'
import { settingsRoute } from '@/app/router/settingsRoutes'
import { loadCurrentUser } from '@/core/auth/currentUser'
import { resetVoiceStore } from '@/features/conversation/voice/voiceStore'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import { STARTUP_ROUTE, STARTUP_VIEW } from '@testkit/seed/features/settings/components/startupFixtures'
import { ON_STATUS, VOICE_INSTALL_JOB, VOICE_INSTALL_START, catalogWire, installJobWire, serveVoice } from '@testkit/seed/features/settings/views/voiceReplies'
import { SYSTEM_ACTIONS, wireBlock, WORKSPACE_ACTIONS } from '@testkit/seed/shared/permissions/capabilities'
import { waitUntil } from '@testkit/time/waitUntil'

const SCREENS = {
  me: {
    account: 'MeAccountSettingsView', theme: 'MeThemeSettingsView', agents: 'SystemAgentSettingsView', card_run: 'MeCardRunSettingsView',
    security: 'MeSecuritySettingsView', cards: 'PhoneCardManage', preferences: 'PhonePreferences',
  },
  manage: { users: 'SystemUsersView', teams: 'TeamsView', workspace: 'WorkspaceListView' },
  system: {
    general: 'SystemGeneralSettingsView', connection: 'SystemConnectionSettingsView', keys: 'SystemKeysSettingsView', logs: 'SystemLogsSettingsView',
    voice: 'SystemVoiceSettingsView', tools: 'SystemToolsSettingsView', work: 'SystemWorkSettingsView', commands: 'SystemCommandSettingsView',
    env: 'SystemEnvSettingsView', agents: 'SystemAgentSettingsView',
  },
} as const

// The screens load on demand; reading them first keeps the waits below about the screens, not about loading files.
beforeAll(async () => {
  const lazy = (settingsRoute.children ?? []).map((route) => route.component).filter((part) => typeof part === 'function')
  await Promise.all([...lazy.map((load) => (load as () => Promise<unknown>)()),
    import('@/app/mobile/panes/more/settings/PhoneCardManage.vue'), import('@/app/mobile/panes/more/settings/PhonePreferences.vue')])
})

beforeEach(() => {
  signedIn()
  apiFake.on('GET /api/v1/*', apiFake.ok({}))
  apiFake.on('GET /api/v1/workspaces', apiFake.ok({ workspaces: [{ workspace_id: 'w1', name: 'Base', status: 'active', capabilities: wireBlock(WORKSPACE_ACTIONS, 'owner') }], can_create: true }))
  apiFake.on('GET /api/v1/projects', apiFake.ok({ projects: [] }))
  apiFake.on('GET /api/v1/system/agents', apiFake.ok({ agents: [] }))
  apiFake.on(STARTUP_ROUTE, apiFake.ok(STARTUP_VIEW))
})

afterEach(resetVoiceStore)

async function mountSettings(admin: boolean, stubs: Record<string, unknown> = {}): Promise<VueWrapper> {
  const person = admin ? { username: 'admin', is_admin: true, capabilities: wireBlock(SYSTEM_ACTIONS, 'system_admin') } : { username: 'kim', is_admin: false }
  apiFake.on('GET /auth/me', apiFake.ok(person))
  await loadCurrentUser()
  const { wrapper } = await mountApp(PhoneSettings, { route: '/', stubs })
  await waitUntil(() => wrapper.find('[data-scope-card="me"]').exists())
  return wrapper
}
const title = (wrapper: VueWrapper) => wrapper.get('h1').text()
const back = (wrapper: VueWrapper) => wrapper.get('.mhead-back').trigger('click')
async function openScope(wrapper: VueWrapper, scope: string) {
  await wrapper.get(`[data-scope-card="${scope}"]`).trigger('click')
  await waitUntil(() => wrapper.find(`[data-scope="${scope}"]`).exists())
}
const rows = (wrapper: VueWrapper) => wrapper.findAll('.mrow').map((row) => row.attributes('data-test')!.replace('mobile-more-open-', ''))

describe('phone settings', () => {
  it.each(Object.entries(SCREENS))('lists the screens of the %s scope, opens each and comes back to the list', async (scope, screens) => {
    const stubs = Object.fromEntries(Object.values(screens).map((name) => [name, { template: `<div data-part="${name}" />` }]))
    const wrapper = await mountSettings(true, stubs)
    await openScope(wrapper, scope)
    const heading = title(wrapper)
    await waitUntil(() => rows(wrapper).length === Object.keys(screens).length)
    expect(rows(wrapper).sort()).toEqual(Object.keys(screens).sort())
    for (const [key, name] of Object.entries(screens)) {
      const row = wrapper.get(`[data-test="mobile-more-open-${key}"]`)
      const label = row.get('.mrow-label').text()
      await row.trigger('click')
      await waitUntil(() => { expect(wrapper.find(`[data-part="${name}"]`).exists(), name).toBe(true) })
      expect(title(wrapper)).toBe(label)
      await back(wrapper)
      await waitUntil(() => wrapper.find(`[data-scope="${scope}"]`).exists())
      expect(title(wrapper)).toBe(heading)
    }
  })

  it('offers a person without permissions their own scope only', async () => {
    const wrapper = await mountSettings(false)
    expect(wrapper.findAll('[data-scope-card]').map((card) => card.attributes('data-scope-card'))).toEqual(['me'])
  })

  it('sends the project scope to the Projects screen', async () => {
    const wrapper = await mountSettings(true)
    await wrapper.get('[data-scope-card="project"]').trigger('click')
    await waitUntil(() => wrapper.emitted('project'))
    expect(wrapper.find('[data-scope-card="project"]').exists()).toBe(true)
  })

  it('draws a wide table as a list whose row opens the other values and the buttons', async () => {
    apiFake.on('GET /api/v1/env-vars', apiFake.ok({ env_vars: [{ var_id: 'v1', name: 'JAVA_HOME', value: '/opt/java', is_secret: false }], builtin: [] }))
    const wrapper = await mountSettings(true)
    await openScope(wrapper, 'system')
    await wrapper.get('[data-test="mobile-more-open-env"]').trigger('click')
    await waitUntil(() => wrapper.find('[data-phone-row="v1"]').exists())
    expect(wrapper.find('table').exists()).toBe(false)
    expect(wrapper.find('.settings-nav').exists()).toBe(false)
    await wrapper.get('[data-phone-row="v1"]').trigger('click')
    const detail = document.querySelector<HTMLElement>('[data-testid="phone-detail"]')!
    expect(detail.textContent).toContain('/opt/java')
    expect(detail.querySelectorAll('[data-edit-var], [data-delete-var]')).toHaveLength(2)
  })

  const inDetail = (selector: string) => document.querySelector<HTMLElement>(`[data-testid="phone-detail"] ${selector}`)

  it('says in the open session why signing it out failed, and not in the next one', async () => {
    const session = (id: string) => ({ session_id: id, device_label: id, ip_display: '10.0.0.1', created_at: '2026-10-20T00:00:00Z', last_used_at: '2026-10-20T01:00:00Z', is_current: false })
    apiFake.on('GET /auth/sessions', apiFake.ok({ sessions: [session('s2'), session('s3')] }))
    const revoke = apiFake.on('DELETE /auth/sessions/:id', serverError('revoke refused'))
    const wrapper = await mountSettings(true)
    await openScope(wrapper, 'me')
    await wrapper.get('[data-test="mobile-more-open-security"]').trigger('click')
    await waitUntil(() => wrapper.find('[data-phone-row="s2"]').exists())
    await wrapper.get('[data-phone-row="s2"]').trigger('click')
    inDetail('[data-testid="revoke-session"]')!.click()
    await waitUntil(() => inDetail('[data-testid="session-detail-error"]') !== null)
    expect(revoke.requests).toHaveLength(1)
    expect(inDetail('[data-testid="session-detail-error"]')!.textContent).not.toBe('')
    document.querySelector<HTMLElement>('[data-testid="phone-detail-close"]')!.click()
    await wrapper.get('[data-phone-row="s3"]').trigger('click')
    expect(inDetail('[data-session="s3"]')).not.toBeNull()
    expect(inDetail('[data-testid="session-detail-error"]')).toBeNull()
  })

  it('keeps the voice model open when a reinstall cannot start, and closes it over the progress when it runs', async () => {
    serveVoice(ON_STATUS, catalogWire(['small'], 'small'))
    const start = apiFake.on(VOICE_INSTALL_START, serverError(), apiFake.ok({ install_id: 'vi_1' }))
    apiFake.on(VOICE_INSTALL_JOB, apiFake.ok(installJobWire({ step: 'downloading' })))
    const wrapper = await mountSettings(true)
    await openScope(wrapper, 'system')
    await wrapper.get('[data-test="mobile-more-open-voice"]').trigger('click')
    await waitUntil(() => wrapper.find('[data-phone-row="whisper.cpp/small"]').exists())
    await wrapper.get('[data-phone-row="whisper.cpp/small"]').trigger('click')
    const reinstall = () => inDetail('[data-testid="voice-installed-reinstall"]')
    reinstall()!.click()
    await waitUntil(() => inDetail('[role="alert"]') !== null)
    expect(wrapper.find('[data-testid="voice-install-progress"]').exists()).toBe(false)
    reinstall()!.click()
    await waitUntil(() => reinstall() === null)
    expect(start.requests).toHaveLength(2)
    expect(wrapper.find('[data-testid="voice-install-progress"] [data-testid="voice-install-cancel"]').exists()).toBe(true)
  })
})

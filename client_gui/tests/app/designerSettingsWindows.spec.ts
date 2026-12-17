import { beforeAll, beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import type { Router } from 'vue-router'
import { consoleCapture, type ConsoleCapture } from '@testkit/browser/consoleCapture'
import { apiFake } from '@testkit/network/apiFake'
import { openShellAt, startShellSession, waitForDesignerShell } from '@testkit/seed/app/shellEntryMount'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const agent = {
  agent_id: 'a1', name: 'laptop', enabled: true, location: 'remote', connection_mode: 'agent_pull', local_executable_path: null, remote_workdir: null,
  max_concurrent_jobs: 4, running_jobs: 0, queued_jobs: 0, workspace_cleanup_enabled: true, workspace_cleanup_retention_hours: 24,
  configured_capabilities: { ai_cli: true, ai_api: false, storage: false }, reported_capabilities: { ai_cli: true, ai_api: null, storage: null },
  effective_capabilities: { ai_cli: true, ai_api: false, storage: false }, registration_status: 'registered', credential_status: 'active',
  has_registration_history: true, enrollment_status: 'none', enrollment_expires_at: null, online_status: 'offline', last_seen_at: null,
  agent_version: null, protocol_version: null, protocol_compatibility: 'unknown', last_rejected_protocol_version: null, last_protocol_rejection_at: null, os: null, architecture: null,
}

const TASKBAR = '[data-test="designer-taskbar"]'
const SETTINGS_CARDS = ['preferences', 'theme'] as const
const WINDOW_OF = { preferences: '[data-test="preferences-window"]', theme: '[data-test="me-theme-window"]', agents: '[data-test="me-agents-window"]' }
const WINDOWS = [WINDOW_OF.preferences, WINDOW_OF.theme]
const every = (state: string, dot: boolean) => SETTINGS_CARDS.map((card) => ({ card, state, dot }))
const inPage = (selector: string) => document.querySelector(selector)
const nameInput = () => inPage('[data-test="me-agents-window"] [data-testid="edit-name"], [data-testid="agent-detail"] [data-testid="edit-name"]') as HTMLInputElement | null
const routeLeaveWarnings = (capture: ConsoleCapture) =>
  capture.entries.filter((entry) => entry.args.some((arg) => typeof arg === 'string' && arg.includes('onBeforeRouteLeave')))

async function press(selector: string) {
  await waitUntil(() => inPage(selector))
  ;(inPage(selector) as HTMLElement).click()
  await settle(3)
}

async function openDesigner(): Promise<{ wrapper: VueWrapper; router: Router }> {
  const opened = await openShellAt('/designer', { designer: true })
  const [{ loadCurrentUser }] = await Promise.all([import('@/core/auth/currentUser'), import('@/features/settings')])
  await loadCurrentUser()
  await waitForDesignerShell(opened.wrapper)
  return opened
}

async function toggleMenu(wrapper: VueWrapper) {
  await wrapper.get(`${TASKBAR} .menu-trigger`).trigger('click')
  await settle(3)
}

async function openCard(wrapper: VueWrapper, card: keyof typeof WINDOW_OF) {
  await toggleMenu(wrapper)
  await wrapper.get(`${TASKBAR} [data-card="${card}"]`).trigger('click')
  await waitUntil(() => inPage(WINDOW_OF[card]))
}

async function cardStates(wrapper: VueWrapper) {
  await toggleMenu(wrapper)
  const states = SETTINGS_CARDS.map((card) => {
    const button = wrapper.get(`${TASKBAR} [data-card="${card}"]`)
    return { card, state: button.attributes('data-card-state'), dot: button.find('[data-test="menu-card-dot"]').exists() }
  })
  await toggleMenu(wrapper)
  return states
}

async function closeDesigner(wrapper: VueWrapper) {
  await wrapper.get('[data-test="designer-menu"][data-menu="file"]').trigger('click')
  await wrapper.get('[data-test="designer-menu-pop"][data-menu="file"] [data-command="designer.close"]').trigger('click')
  await settle(5)
}

async function editAgentName(wrapper: VueWrapper, name: string) {
  await openCard(wrapper, 'agents')
  await press('[data-test="me-agents-window"] [data-edit-agent="a1"]')
  await waitUntil(() => nameInput())
  const input = nameInput()!
  input.value = name
  input.dispatchEvent(new Event('input'))
  await settle(3)
}

beforeAll(async () => {
  await Promise.all([import('@/app/App.vue'), import('@/app/router/index'), import('@/features/designer'), import('@/features/settings')])
})

beforeEach(() => {
  startShellSession()
  apiFake.on('GET /api/v1/me/agents', apiFake.ok({ agents: [agent] }))
})

describe('the settings windows over the Designer in the real App', () => {
  it('opens Preferences and Theme from their menu cards and marks both cards with a dot', async () => {
    const { wrapper } = await openDesigner()
    expect(await cardStates(wrapper)).toEqual(every('closed', false))
    await openCard(wrapper, 'preferences')
    await openCard(wrapper, 'theme')
    expect(await cardStates(wrapper)).toEqual(every('open', true))
  })

  it('closes the open Preferences and Theme windows when the Designer is left and shows them closed on return', async () => {
    const { wrapper, router } = await openDesigner()
    await openCard(wrapper, 'preferences')
    await openCard(wrapper, 'theme')
    await closeDesigner(wrapper)
    await waitUntil(() => router.currentRoute.value.fullPath === '/')
    expect(wrapper.find('[data-test="designer-shell"]').exists()).toBe(false)
    expect(WINDOWS.map((selector) => inPage(selector))).toEqual([null, null])
    await router.push('/designer')
    await waitForDesignerShell(wrapper)
    expect(WINDOWS.map((selector) => inPage(selector))).toEqual([null, null])
    expect(await cardStates(wrapper)).toEqual(every('closed', false))
  })

  it('asks before leaving the Designer over an unsaved agent edit, keeps it on stay and drops it on discard', async () => {
    const capture = consoleCapture(['warn'])
    const { wrapper, router } = await openDesigner()
    await editAgentName(wrapper, 'unsaved')

    await closeDesigner(wrapper)
    await waitUntil(() => inPage('[data-testid="leave-confirm"]'))
    await press('[data-testid="leave-stay"]')
    await settle(5)
    expect(router.currentRoute.value.name).toBe('designer')
    expect(wrapper.find('[data-test="designer-shell"]').exists()).toBe(true)
    expect(nameInput()?.value).toBe('unsaved')
    expect(inPage('[data-testid="leave-confirm"]')).toBeNull()

    await closeDesigner(wrapper)
    await waitUntil(() => inPage('[data-testid="leave-confirm"]'))
    await press('[data-testid="leave-discard"]')
    await waitUntil(() => router.currentRoute.value.fullPath === '/')
    expect(wrapper.find('[data-test="designer-shell"]').exists()).toBe(false)
    expect(inPage('[data-test="me-agents-window"]')).toBeNull()
    expect(nameInput()).toBeNull()
    expect(apiFake.requests.filter((request) => request.method !== 'GET' && request.path.startsWith('/api/v1/me/agents'))).toEqual([])
    expect(routeLeaveWarnings(capture)).toEqual([])
  })
})

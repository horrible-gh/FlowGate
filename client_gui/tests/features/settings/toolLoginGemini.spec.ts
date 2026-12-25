import { DOMWrapper, type VueWrapper } from '@vue/test-utils'
import { beforeEach, expect, it } from 'vitest'
import { TOOLS_POLL_MS, type LoginTool } from '@/features/settings/systemToolsApi'
import { LOGIN_TOOLS, forgetTool } from '@/features/settings/toolLogin'
import ToolLoginWindows from '@/features/settings/ToolLoginWindows.vue'
import SystemToolsSettingsView from '@/features/settings/views/SystemToolsSettingsView.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type RouteHandle } from '@testkit/network/apiFake'
import {
  LOGIN_CODE, LOGIN_READ, LOGIN_START, PROVIDER_TEST, installedCli, loginWire, serveTools, toolsWire,
} from '@testkit/seed/features/settings/views/toolsReplies'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// The login window of Gemini, and Claude and Gemini side by side: both take a pasted code.

const id = (name: string) => `[data-testid="${name}"]`
const page = new DOMWrapper(document.body)

let clock: FakeClock
let start: RouteHandle
/** What the server answers for the login of a tool now. */
let now: Partial<Record<LoginTool, Record<string, unknown>>>
const says = (tool: LoginTool, state: string, extra = {}) => { now[tool] = loginWire(tool, state, extra) }

const line = (w: VueWrapper, tool: LoginTool) => w.get(`[data-tool="${tool}"]`)
const state = (w: VueWrapper, tool: LoginTool) => line(w, tool).get(id('tool-state')).text()
const content = (tool: LoginTool) => page.get(`[data-login="${tool}"]`)
const inWindow = (tool: LoginTool, name: string) => content(tool).get(id(name))
const typed = (tool: LoginTool) => (inWindow(tool, 'login-code').element as HTMLInputElement).value

async function tick() {
  await clock.advance(TOOLS_POLL_MS)
  await settle(2)
}

async function openScreen(): Promise<VueWrapper> {
  serveTools(toolsWire({ claude: installedCli('claude'), gemini: installedCli('gemini') }))
  await mountApp(ToolLoginWindows)
  const { wrapper } = await mountApp(SystemToolsSettingsView, {
    route: '/', stubs: { SettingsShell: { template: '<div><slot /></div>' }, SettingsIcon: true },
  })
  await waitUntil(() => wrapper.find('[data-tool="git"]').exists())
  return wrapper
}

async function logIn(w: VueWrapper, tool: LoginTool) {
  await line(w, tool).get(id('tool-toggle')).trigger('click')
  await line(w, tool).get(id('tool-login')).trigger('click')
  await waitUntil(() => page.find(`[data-login="${tool}"]`).exists())
  await settle(2)
}

beforeEach(() => {
  LOGIN_TOOLS.forEach(forgetTool)
  clock = fakeClock()
  now = { claude: loginWire('claude', 'waiting'), gemini: loginWire('gemini', 'waiting') }
  start = apiFake.on(LOGIN_START, (request) => apiFake.ok(loginWire((request.body as { tool: LoginTool }).tool, 'starting')))
  apiFake.on(LOGIN_READ, (request) => apiFake.ok(now[request.path.includes('claude') ? 'claude' : 'gemini']))
})

it('logs Gemini in as Claude, and starts again after a wrong code', async () => {
  const w = await openScreen()
  apiFake.on(PROVIDER_TEST, apiFake.ok({ status: 'ok' }))
  const send = apiFake.on(LOGIN_CODE, apiFake.ok(loginWire('gemini', 'checking')))
  await logIn(w, 'gemini')
  await tick()
  expect(content('gemini').element.closest('.ui-modeless-panel')?.querySelector('.ui-modeless-title')?.textContent?.trim()).toBe('Gemini 로그인')
  expect(inWindow('gemini', 'login-page').attributes('href')).toBe('https://login.example/gemini')
  expect(content('gemini').find(id('login-user-code')).exists()).toBe(false)
  await inWindow('gemini', 'login-code').setValue('wrong')
  says('gemini', 'failed', { error: 'login_failed' })
  await content('gemini').get('form').trigger('submit')
  await settle(2)
  await tick()
  expect(content('gemini').text()).toBe('로그인하지 못했습니다다시 시도')
  says('gemini', 'waiting')
  await inWindow('gemini', 'login-retry').trigger('click')
  await settle(2)
  await tick()
  expect(typed('gemini')).toBe('')
  await inWindow('gemini', 'login-code').setValue('right')
  says('gemini', 'done')
  await content('gemini').get('form').trigger('submit')
  await settle(2)
  await tick()
  await waitUntil(() => expect(state(w, 'gemini')).toBe('연결됨'))
  expect(start.requests.map((r) => r.body)).toEqual([{ tool: 'gemini' }, { tool: 'gemini' }])
  expect(send.requests.map((r) => r.body)).toEqual([{ code: 'wrong' }, { code: 'right' }])
})

it('keeps the codes typed for Claude and Gemini apart', async () => {
  const w = await openScreen()
  const send = apiFake.on(LOGIN_CODE, apiFake.ok(loginWire('claude', 'waiting', { error: 'code_incomplete' })))
  await logIn(w, 'claude')
  await logIn(w, 'gemini')
  await tick()
  await inWindow('claude', 'login-code').setValue('for-claude')
  expect([typed('claude'), typed('gemini')]).toEqual(['for-claude', ''])
  await inWindow('gemini', 'login-code').setValue('for-gemini')
  await content('claude').get('form').trigger('submit')
  await settle(2)
  expect([typed('claude'), typed('gemini')]).toEqual(['', 'for-gemini'])
  expect(send.requests.map((r) => [r.path, r.body])).toEqual([['/api/v1/system/tools/logins/claude-login/code', { code: 'for-claude' }]])
  await inWindow('claude', 'login-code').setValue('again')
  says('claude', 'waiting', { id: 'claude-next-login' })
  await tick()
  expect([typed('claude'), typed('gemini')]).toEqual(['', 'for-gemini'])
})

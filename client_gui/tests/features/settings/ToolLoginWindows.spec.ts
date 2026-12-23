import { DOMWrapper, type VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it, onTestFinished } from 'vitest'
import { onRequestLeaving } from '@shared/permissions/requestSignal'
import { TOOLS_POLL_MS } from '@/features/settings/systemToolsApi'
import { LOGIN_TOOLS, forgetTool } from '@/features/settings/toolLogin'
import ToolLoginWindows from '@/features/settings/ToolLoginWindows.vue'
import SystemToolsSettingsView from '@/features/settings/views/SystemToolsSettingsView.vue'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { openShellAt, startShellSession } from '@testkit/seed/app/shellEntryMount'
import {
  LOGIN_CANCEL, LOGIN_CODE, LOGIN_READ, LOGIN_START, PROVIDER_TEST, TOOLS_INSTALL, TOOLS_REMOVE,
  installedCli, itemWire, jobWire, loginWire, serveTools, toolsWire,
} from '@testkit/seed/features/settings/views/toolsReplies'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// The login windows of Claude and Codex together with the tool installation screen that starts them: what a window shows
// for every state of the server, cancel, minimize, leaving the screen, and what the row says meanwhile.

type Tool = 'claude' | 'codex'

const id = (name: string) => `[data-testid="${name}"]`
const page = new DOMWrapper(document.body)
const BOTH = { claude: installedCli('claude'), codex: installedCli('codex') }

let clock: FakeClock
/** What the server answers for the login of a tool now. */
let now: Record<Tool, Reply>

const toolOf = (request: RecordedRequest) => request.path.split('/').find((part) => part.endsWith('-login'))!.split('-')[0] as Tool
const says = (tool: Tool, state: string, extra = {}) => { now[tool] = apiFake.ok(loginWire(tool, state, extra)) }

/** The login routes; every test may replace one. */
function serveLogins() {
  now = { claude: apiFake.ok(loginWire('claude', 'waiting')), codex: apiFake.ok(loginWire('codex', 'waiting')) }
  return {
    start: apiFake.on(LOGIN_START, (request) => apiFake.ok(loginWire((request.body as { tool: Tool }).tool, 'starting'))),
    read: apiFake.on(LOGIN_READ, (request) => now[toolOf(request)]),
    cancel: apiFake.on(LOGIN_CANCEL, (request) => apiFake.ok(loginWire(toolOf(request), 'cancelled'))),
  }
}

async function openScreen(): Promise<VueWrapper> {
  const { wrapper } = await mountApp(SystemToolsSettingsView, {
    route: '/', stubs: { SettingsShell: { template: '<div><slot /></div>' }, SettingsIcon: true },
  })
  await waitUntil(() => wrapper.find('[data-tool="git"]').exists())
  return wrapper
}

const line = (w: VueWrapper, tool: Tool) => w.get(`[data-tool="${tool}"]`)
const state = (w: VueWrapper, tool: Tool) => line(w, tool).get(id('tool-state')).text()
const button = (w: VueWrapper, tool: Tool) => line(w, tool).get('.tx-act button').text()
const content = (tool: Tool) => page.find(`[data-login="${tool}"]`)
const panel = (tool: Tool) => content(tool).element.closest('.ui-modeless-panel') as HTMLElement
const press = (tool: Tool, action: string) => new DOMWrapper(panel(tool)).get(`[data-modeless-action="${action}"]`).trigger('click')
const inWindow = (tool: Tool, name: string) => content(tool).get(id(name))
const result = (tool: Tool) => inWindow(tool, 'login-result').text()

async function tick() {
  await clock.advance(TOOLS_POLL_MS)
  await settle(2)
}

/** Opens the row and presses its login button; the first answer of the server is read. */
async function logIn(w: VueWrapper, tool: Tool) {
  await line(w, tool).get(id('tool-toggle')).trigger('click')
  await line(w, tool).get(id('tool-login')).trigger('click')
  await waitUntil(() => content(tool).exists())
  await settle(2)
}

async function screenWithWindows(rows: Record<string, unknown> = BOTH) {
  serveTools(toolsWire(rows))
  const routes = serveLogins()
  const { wrapper: host } = await mountApp(ToolLoginWindows)
  return { w: await openScreen(), host, ...routes }
}

beforeEach(() => {
  LOGIN_TOOLS.forEach(forgetTool)
  clock = fakeClock()
})

describe('what a window shows', () => {
  it('starts Codex, then shows the page link and the code with its copy button', async () => {
    const clipboard = clipboardFake()
    const { w, start, read } = await screenWithWindows()
    await clock.advance(5 * TOOLS_POLL_MS)
    expect(read.requests).toHaveLength(0)
    await logIn(w, 'codex')
    expect(start.requests.map((r) => r.body)).toEqual([{ tool: 'codex' }])
    expect(content('codex').find('.ui-loading-state').exists()).toBe(true)
    expect(panel('codex').querySelector('.ui-modeless-title')?.textContent?.trim()).toBe('Codex 로그인')
    expect([state(w, 'codex'), button(w, 'codex')]).toEqual(['로그인 중', '창 보기'])
    await tick()
    const link = inWindow('codex', 'login-page')
    expect(['href', 'target', 'rel'].map((name) => link.attributes(name))).toEqual(['https://login.example/codex', '_blank', 'noopener noreferrer'])
    expect(inWindow('codex', 'login-user-code').text()).toBe('ABCD-12345')
    expect(content('codex').text()).toContain('승인을 기다리는 중')
    await content('codex').get('.tl-do button').trigger('click')
    await waitUntil(() => expect(clipboard.writes).toEqual(['ABCD-12345']))
  })

  it('follows a login without asking for the permissions again', async () => {
    const { w, read } = await screenWithWindows()
    await logIn(w, 'codex')
    const signals: string[] = []
    onTestFinished(onRequestLeaving((path) => { signals.push(path) }))
    for (let n = 0; n < 3; n += 1) await tick()
    expect(read.requests).toHaveLength(3)
    expect(signals).toEqual([])
  })

  it('takes the code of Claude, keeps it nowhere, and asks again for a code cut short', async () => {
    const { w } = await screenWithWindows()
    const send = apiFake.on(LOGIN_CODE, apiFake.ok(loginWire('claude', 'checking')))
    await logIn(w, 'claude')
    await tick()
    expect(content('claude').find(id('login-user-code')).exists()).toBe(false)
    await inWindow('claude', 'login-code').setValue(' secret#one ')
    says('claude', 'waiting', { error: 'code_incomplete' })
    await content('claude').get('form').trigger('submit')
    expect(result('claude')).toBe('연결 확인 중')
    expect(state(w, 'claude')).toBe('연결 확인 중')
    await settle(2)
    await tick()
    expect(send.requests.map((r) => r.body)).toEqual([{ code: 'secret#one' }])
    expect(inWindow('claude', 'login-code-error').text()).toBe('코드를 끝까지 복사해 붙여넣으세요')
    expect((inWindow('claude', 'login-code').element as HTMLInputElement).value).toBe('')
    expect(JSON.stringify([{ ...localStorage }, { ...sessionStorage }]) + document.body.innerHTML).not.toContain('secret')
  })

  it('shows a refused code under the field and sends nothing for an empty one', async () => {
    const { w } = await screenWithWindows()
    const send = apiFake.on(LOGIN_CODE, httpError(422, { ok: false, error: 'code_invalid' }))
    await logIn(w, 'claude')
    await tick()
    await content('claude').get('form').trigger('submit')
    expect(send.requests).toHaveLength(0)
    await inWindow('claude', 'login-code').setValue('nonsense')
    await content('claude').get('form').trigger('submit')
    await waitUntil(() => expect(inWindow('claude', 'login-code-error').text()).toBe('올바른 코드가 아닙니다'))
    expect((inWindow('claude', 'login-code').element as HTMLInputElement).value).toBe('')
  })

  it('tests the connection after the login and closes without a cancel', async () => {
    const { w, read, cancel } = await screenWithWindows()
    const hold = apiFake.hold()
    const test = apiFake.on(PROVIDER_TEST, hold.reply)
    await logIn(w, 'codex')
    says('codex', 'done')
    await tick()
    expect([result('codex'), state(w, 'codex'), button(w, 'codex')]).toEqual(['연결 확인 중', '연결 확인 중', '창 보기'])
    hold.release(apiFake.ok({ status: 'ok' }))
    await waitUntil(() => expect(result('codex')).toBe('로그인됐고 연결도 확인했습니다'))
    expect([state(w, 'codex'), button(w, 'codex')]).toEqual(['연결됨', '연결 테스트'])
    await inWindow('codex', 'login-close').trigger('click')
    expect(content('codex').exists()).toBe(false)
    await tick()
    expect([test.requests.length, read.requests.length, cancel.requests.length]).toEqual([1, 1, 0])
    expect(state(w, 'codex')).toBe('연결됨')
  })

  it('says only why the connection failed in the window, also the output in the row, and tests again', async () => {
    const { w, start } = await screenWithWindows()
    apiFake.on(PROVIDER_TEST, apiFake.ok({ status: 'command_failed', reason: 'command_failed', stderr_tail: 'Permission denied' }), apiFake.ok({ status: 'ok' }))
    await logIn(w, 'codex')
    says('codex', 'done')
    await tick()
    expect(content('codex').text()).toBe('명령이 오류로 끝났습니다.다시 시도')
    expect(state(w, 'codex')).toBe('연결 실패')
    expect(['tool-error', 'tool-output'].map((name) => line(w, 'codex').get(id(name)).text())).toEqual(['명령이 오류로 끝났습니다.', 'Permission denied'])
    await inWindow('codex', 'login-retry').trigger('click')
    await waitUntil(() => expect(result('codex')).toBe('로그인됐고 연결도 확인했습니다'))
    expect(start.requests).toHaveLength(1)
  })

  it('says login required when the test does, and then starts a new login', async () => {
    const { w, start } = await screenWithWindows()
    apiFake.on(PROVIDER_TEST, apiFake.ok({ status: 'login_required', reason: 'login_required' }))
    await logIn(w, 'codex')
    says('codex', 'done')
    await tick()
    expect([result('codex'), state(w, 'codex'), button(w, 'codex')]).toEqual(['로그인 필요', '로그인 필요', '로그인'])
    await inWindow('codex', 'login-retry').trigger('click')
    await settle(2)
    expect(start.requests).toHaveLength(2)
    expect(content('codex').find('.ui-loading-state').exists()).toBe(true)
  })

  it('only says logged in for a tool that is no AI provider', async () => {
    const { w } = await screenWithWindows({ codex: installedCli('codex', { provider: null }) })
    await logIn(w, 'codex')
    says('codex', 'done')
    await tick()
    expect(result('codex')).toBe('로그인됐습니다')
    expect(content('codex').findAll('button').map((b) => b.text())).toEqual(['닫기'])
    expect(state(w, 'codex')).toBe('설치됨')
  })

  it.each([
    ['login_timeout', null, '코드를 입력할 시간이 지났습니다'],
    ['login_failed', 'Error: denied', '로그인하지 못했습니다'],
    ['login_start_failed', null, '로그인을 시작하지 못했습니다'],
    ['login_save_failed', null, '로그인 정보를 저장하지 못했습니다'],
  ])('shows a login that failed with %s and starts again', async (error, detail, text) => {
    const { w, start } = await screenWithWindows()
    await logIn(w, 'claude')
    says('claude', 'failed', { error, detail })
    await tick()
    expect(content('claude').text()).toBe(`${text}다시 시도`)
    expect([state(w, 'claude'), button(w, 'claude')]).toEqual(['로그인 실패', '창 보기'])
    says('claude', 'waiting')
    await inWindow('claude', 'login-retry').trigger('click')
    await settle(2)
    await tick()
    expect(start.requests).toHaveLength(2)
    expect(content('claude').find(id('login-code')).exists()).toBe(true)
  })

  it('shows a refused start', async () => {
    const { w } = await screenWithWindows()
    apiFake.on(LOGIN_START, httpError(409, { ok: false, error: 'install_busy' }))
    await logIn(w, 'codex')
    expect(result('codex')).toBe('다른 설치가 진행 중입니다.')
  })
})

describe('the end of a login', () => {
  it('cancels with the close button, not with Esc, and puts the row back', async () => {
    const { w, read, cancel } = await screenWithWindows()
    apiFake.on(PROVIDER_TEST, apiFake.ok({ status: 'login_required' }))
    await line(w, 'claude').get(id('tool-test')).trigger('click')
    await waitUntil(() => state(w, 'claude') === '로그인 필요')
    await line(w, 'claude').get(`.tx-act ${id('tool-login')}`).trigger('click')
    await waitUntil(() => content('claude').exists())
    await tick()
    await inWindow('claude', 'login-code').trigger('keydown', { key: 'Escape' })
    expect(content('claude').exists()).toBe(true)
    await press('claude', 'close')
    expect(content('claude').exists()).toBe(false)
    expect([state(w, 'claude'), button(w, 'claude')]).toEqual(['로그인 필요', '로그인'])
    await settle(2)
    expect(cancel.requests.map((r) => r.path)).toEqual(['/api/v1/system/tools/logins/claude-login'])
    const reads = read.requests.length
    await clock.advance(5 * TOOLS_POLL_MS)
    expect(read.requests).toHaveLength(reads)
  })

  it('cancels a login whose window was closed before the server had answered the start', async () => {
    const { w, cancel } = await screenWithWindows()
    const hold = apiFake.hold()
    apiFake.on(LOGIN_START, hold.reply)
    await logIn(w, 'codex')
    await press('codex', 'close')
    expect(cancel.requests).toHaveLength(0)
    hold.release(apiFake.ok(loginWire('codex', 'starting')))
    await waitUntil(() => expect(cancel.requests).toHaveLength(1))
    expect(content('codex').exists()).toBe(false)
  })

  it('tests the connection when the login was saved before the cancel arrived', async () => {
    const { w } = await screenWithWindows()
    apiFake.on(LOGIN_CANCEL, apiFake.ok(loginWire('codex', 'done')))
    apiFake.on(PROVIDER_TEST, apiFake.ok({ status: 'ok' }))
    await logIn(w, 'codex')
    await press('codex', 'close')
    await waitUntil(() => state(w, 'codex') === '연결됨')
    expect(content('codex').exists()).toBe(false)
  })

  it('closes the window when the login was started again somewhere else', async () => {
    const { w, cancel } = await screenWithWindows()
    await logIn(w, 'codex')
    says('codex', 'cancelled')
    await tick()
    expect(content('codex').exists()).toBe(false)
    expect(state(w, 'codex')).toBe('설치됨')
    expect(cancel.requests).toHaveLength(0)
  })

  it('goes on after a dropped connection, but not when the server no longer knows the login', async () => {
    const { w } = await screenWithWindows()
    apiFake.on('GET /auth/connection-check', apiFake.ok({ ok: true }))
    await logIn(w, 'codex')
    now.codex = networkError()
    await tick()
    says('codex', 'waiting')
    await clock.advance(10 * TOOLS_POLL_MS)
    await waitUntil(() => expect(inWindow('codex', 'login-user-code').text()).toBe('ABCD-12345'))
    now.codex = httpError(500)
    await tick()
    expect(content('codex').find(id('login-user-code')).exists()).toBe(true)
    now.codex = httpError(404, { ok: false, error: 'login_not_found' })
    await tick()
    expect(result('codex')).toBe('로그인하지 못했습니다')
    expect(inWindow('codex', 'login-retry').text()).toBe('다시 시도')
  })

  it.each(['tool-reinstall', 'tool-remove'])('closes the window of the tool after %s', async (action) => {
    const { w } = await screenWithWindows()
    apiFake.on(PROVIDER_TEST, apiFake.ok({ status: 'ok' }))
    apiFake.on(TOOLS_INSTALL, apiFake.ok(jobWire([itemWire('codex', { state: 'done', stage: 'done' })], { state: 'done' })))
    apiFake.on(TOOLS_REMOVE, apiFake.ok({ ok: true }))
    await logIn(w, 'codex')
    expect(line(w, 'codex').find(id(action)).exists()).toBe(false)
    says('codex', 'done')
    await tick()
    await line(w, 'codex').get(id(action)).trigger('click')
    await settle(2)
    if (action === 'tool-remove') await page.findAll('.ui-confirm-actions button')[1]!.trigger('click')
    await waitUntil(() => !content('codex').exists())
    expect(state(w, 'codex')).toBe('설치됨')
  })
})

describe('beside the rest of the app', () => {
  it('keeps two logins apart, and brings a minimized window back to the front', async () => {
    const { w } = await screenWithWindows()
    await logIn(w, 'codex')
    await logIn(w, 'claude')
    await press('codex', 'minimize')
    expect(content('codex').element.parentElement!.style.display).toBe('none')
    says('claude', 'failed', { error: 'login_failed' })
    await tick()
    expect([state(w, 'claude'), state(w, 'codex')]).toEqual(['로그인 실패', '로그인 중'])
    await line(w, 'codex').get(id('tool-show-login')).trigger('click')
    await settle(2)
    expect(content('codex').element.parentElement!.style.display).toBe('')
    expect(inWindow('codex', 'login-user-code').text()).toBe('ABCD-12345')
    expect(Number(panel('codex').style.zIndex)).toBeGreaterThan(Number(panel('claude').style.zIndex))
  })

  it('goes on while the screen is left, and stops asking when the windows are gone', async () => {
    const { w, host, read } = await screenWithWindows()
    await logIn(w, 'codex')
    w.unmount()
    await tick()
    expect(inWindow('codex', 'login-user-code').text()).toBe('ABCD-12345')
    const back = await openScreen()
    expect([state(back, 'codex'), button(back, 'codex')]).toEqual(['로그인 중', '창 보기'])
    host.unmount()
    const reads = read.requests.length
    await clock.advance(5 * TOOLS_POLL_MS)
    expect(read.requests).toHaveLength(reads)
  })

  it('stays open in the real App on another settings screen and on the dashboard', async () => {
    startShellSession()
    serveTools(toolsWire(BOTH))
    const { read } = serveLogins()
    const { wrapper, router } = await openShellAt('/')
    // The windows load on demand: have their module ready, so the wait below is not for the compiler.
    const [{ loadCurrentUser }] = await Promise.all([import('@/core/auth/currentUser'), import('@/features/settings')])
    await loadCurrentUser()
    await router.push('/settings/system/tools')
    await waitUntil(() => wrapper.find('[data-tool="codex"]').exists())
    await logIn(wrapper, 'codex')
    for (const path of ['/settings/system/voice', '/']) {
      await router.push(path)
      const reads = read.requests.length
      await tick()
      expect(router.currentRoute.value.path).toBe(path)
      expect(wrapper.find('[data-tool="codex"]').exists()).toBe(false)
      expect(inWindow('codex', 'login-user-code').text()).toBe('ABCD-12345')
      expect(read.requests.length).toBeGreaterThan(reads)
    }
    await router.push('/settings/system/tools')
    await waitUntil(() => wrapper.find('[data-tool="codex"]').exists())
    expect(button(wrapper, 'codex')).toBe('창 보기')
  })
})

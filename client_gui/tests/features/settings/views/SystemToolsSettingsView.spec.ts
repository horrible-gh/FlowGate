import { DOMWrapper, type VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it, onTestFinished } from 'vitest'
import i18n from '@shared/i18n'
import { onRequestLeaving } from '@shared/permissions/requestSignal'
import { TOOLS_POLL_MS } from '@/features/settings/systemToolsApi'
import { LOGIN_TOOLS, forgetTool } from '@/features/settings/toolLogin'
import SystemToolsSettingsView from '@/features/settings/views/SystemToolsSettingsView.vue'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import {
  MISSING, PROVIDER_TEST, TOOLS_CANCEL, TOOLS_INSTALL, TOOLS_JOB, TOOLS_READ, TOOLS_REMOVE,
  installed, installedCli, itemWire, jobWire, onSystem, serveTools, toolsWire,
} from '@testkit/seed/features/settings/views/toolsReplies'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// System > tool installation: one list with the state and the one button of every tool, what an opened row offers, install
// with progress and cancel, connection test, delete. The login windows have a spec of their own.

const id = (name: string) => `[data-testid="${name}"]`
const page = new DOMWrapper(document.body)

async function open(locale: 'ko' | 'en' | 'ja' = 'ko'): Promise<VueWrapper> {
  const { wrapper } = await mountApp(SystemToolsSettingsView, {
    route: '/',
    locale,
    stubs: { SettingsShell: { template: '<div><slot name="nav" /><slot /></div>' }, SettingsSubnav: true, SettingsIcon: true },
  })
  await waitUntil(() => wrapper.find('[data-tool="git"]').exists())
  return wrapper
}

const line = (w: VueWrapper, tool: string) => w.get(`[data-tool="${tool}"]`)
const state = (w: VueWrapper, tool: string) => line(w, tool).get(id('tool-state')).text()
const idsOf = (w: VueWrapper, tool: string, area: string) => line(w, tool).findAll(`${area} button`).map((b) => b.attributes('data-testid'))
/** The button of a row, by test id: never more than one. */
const button = (w: VueWrapper, tool: string) => idsOf(w, tool, '.tx-act')
const foot = (w: VueWrapper, tool: string) => idsOf(w, tool, '.tx-foot')
const isOff = (w: VueWrapper, tool: string, name: string) => line(w, tool).get(id(name)).attributes('disabled') !== undefined
const toggle = (w: VueWrapper, tool: string) => line(w, tool).get(id('tool-toggle')).trigger('click')

// Connection tests belong to the app and outlive the screen.
beforeEach(() => { LOGIN_TOOLS.forEach(forgetTool) })

describe('the list', () => {
  it('shows every tool in one list with one word for installed and at most one button', async () => {
    serveTools(toolsWire({ git: onSystem('git'), node: MISSING, claude: { ...MISSING, skipped: true }, codex: installedCli('codex') }))
    const w = await open()
    expect(w.findAll('[data-tool]').map((l) => l.attributes('data-tool'))).toEqual(['git', 'node', 'claude', 'codex', 'gemini'])
    expect(w.find('table').exists()).toBe(false)
    expect(['git', 'node', 'claude', 'codex', 'gemini'].map((tool) => state(w, tool))).toEqual(['설치됨', '설치 안 됨', '건너뜀', '설치됨', '직접 설치'])
    expect(['git', 'node', 'claude', 'codex', 'gemini'].map((tool) => button(w, tool))).toEqual([[], ['tool-install'], ['tool-install'], ['tool-test'], []])
    expect(line(w, 'git').get(id('tool-version')).text()).toBe('2.47.3')
    expect(w.find(id('tool-path')).exists()).toBe(false)
  })

  it('leaves out the former headings, notes and login command, also in a container', async () => {
    serveTools(toolsWire({ git: onSystem('git'), claude: installedCli('claude'), codex: installedCli('codex') }, { in_container: true }))
    const w = await open()
    for (const tool of ['git', 'claude', 'codex']) await toggle(w, tool)
    for (const text of ['필수', 'AI 도구', '시스템에 설치됨', '로그인 확인 안 됨', '컨테이너', '서버를 실행하는 계정', 'claude login', '직접 설치해야']) {
      expect(w.text(), text).not.toContain(text)
    }
    expect(w.find('[aria-haspopup]').exists()).toBe(false)
  })

  it('opens an installed tool only, and closes it again', async () => {
    serveTools(toolsWire({ git: onSystem('git'), claude: installedCli('claude'), gemini: onSystem('agy') }))
    const w = await open()
    expect(['git', 'node', 'claude', 'codex', 'gemini'].map((tool) => line(w, tool).find(id('tool-toggle')).exists())).toEqual([true, false, true, false, false])
    expect(state(w, 'gemini')).toBe('있음')
    await toggle(w, 'git')
    await toggle(w, 'claude')
    expect(line(w, 'git').get(id('tool-toggle')).attributes('aria-expanded')).toBe('true')
    expect(line(w, 'git').get(id('tool-path')).text()).toBe('/usr/bin/git')
    expect(line(w, 'git').find(id('tool-permission')).exists()).toBe(false)
    expect(line(w, 'claude').get(id('tool-permission')).text()).toBe('AI 설정에서 바꿀 수 있습니다')
    await toggle(w, 'claude')
    expect(line(w, 'claude').find(id('tool-path')).exists()).toBe(false)
    expect(line(w, 'git').find(id('tool-path')).exists()).toBe(true)
  })

  it('offers reinstall and delete only for a tool FlowGate installed, and update when there is a newer version', async () => {
    serveTools(toolsWire({
      git: installed('git', { update_version: '2.56.1.2' }), node: installed('node', { can_remove: false }),
      claude: { ...onSystem('claude'), provider: null }, codex: installedCli('codex'),
    }))
    const w = await open()
    for (const tool of ['git', 'node', 'claude', 'codex']) await toggle(w, tool)
    expect(foot(w, 'git')).toEqual(['tool-update', 'tool-reinstall', 'tool-remove'])
    expect(foot(w, 'node')).toEqual(['tool-reinstall', 'tool-remove'])
    expect(foot(w, 'claude')).toEqual(['tool-login'])
    expect(foot(w, 'codex')).toEqual(['tool-login', 'tool-reinstall', 'tool-remove'])
    expect([isOff(w, 'node', 'tool-remove'), isOff(w, 'codex', 'tool-remove')]).toEqual([true, false])
    expect(line(w, 'node').get(id('tool-remove')).attributes('title')).toBe('Claude나 Codex가 쓰고 있어 삭제할 수 없습니다.')
  })

  it('shows why an install failed, install again, and the log on request', async () => {
    const failed = { state: 'failed', can_install: true, error: 'npm_failed' }
    serveTools(toolsWire({ codex: failed, claude: { ...failed, error: 'interrupted' } }, {
      install: jobWire([itemWire('codex', { state: 'failed', error: 'npm_failed', log_tail: ['$ npm install', 'ETIMEDOUT'] })], { state: 'failed', cancellable: false }),
    }))
    const w = await open()
    expect(state(w, 'codex')).toBe('설치 실패')
    expect(line(w, 'codex').get(id('tool-error')).text()).toBe('npm 설치에 실패했습니다.')
    expect(line(w, 'codex').get(id('tool-install')).text()).toBe('다시 설치')
    expect(line(w, 'codex').find(id('tool-log')).exists()).toBe(false)
    await line(w, 'codex').get(id('tool-details')).trigger('click')
    expect(line(w, 'codex').get(id('tool-log')).text()).toBe('$ npm install\nETIMEDOUT')
    expect(line(w, 'claude').get(id('tool-error')).text()).toBe('서버가 다시 시작되어 설치가 멈췄습니다')
  })

  it('shows the command for a Git that has to be installed by hand and looks again', async () => {
    const clipboard = clipboardFake()
    const command = 'sudo apt-get install -y git'
    const tools = serveTools(toolsWire({ git: { can_install: false, manual_command: command } }), toolsWire({ git: onSystem('git') }))
    const w = await open()
    expect(line(w, 'git').get(id('tool-manual-command')).text()).toBe(command)
    expect(button(w, 'git')).toEqual(['tool-recheck'])
    await line(w, 'git').get(`${id('tool-by-hand')} button`).trigger('click')
    await waitUntil(() => expect(clipboard.writes).toEqual([command]))
    await line(w, 'git').get(id('tool-recheck')).trigger('click')
    await waitUntil(() => state(w, 'git') === '설치됨')
    expect(tools.requests).toHaveLength(2)
  })

  it('names the package manager when the distribution is unknown', async () => {
    serveTools(toolsWire({ git: { can_install: false } }))
    const w = await open()
    expect(line(w, 'git').get(id('tool-by-hand')).text()).toBe('배포판의 패키지 관리자로 git을 설치하세요')
  })

  it('shows failed start steps in one line above the list', async () => {
    serveTools(toolsWire({}, { startup_errors: ['system_paths', 'ai_providers'] }))
    const w = await open()
    expect(w.get(id('tools-startup-errors')).text()).toBe('설치한 도구를 반영하지 못했습니다: 카드 · 채팅 명령 PATH, AI 제공자 등록')
  })
})

describe('connection test', () => {
  it('is off for a tool that is no AI provider, and says so under the row', async () => {
    serveTools(toolsWire({ claude: installedCli('claude'), codex: installedCli('codex', { provider: null }) }))
    const w = await open()
    expect([isOff(w, 'claude', 'tool-test'), isOff(w, 'codex', 'tool-test')]).toEqual([false, true])
    expect(line(w, 'codex').get(id('tool-unregistered')).text()).toBe('AI 제공자에 등록되지 않음')
    expect(line(w, 'claude').find(id('tool-unregistered')).exists()).toBe(false)
  })

  it.each([
    ['ok', {}, '연결됨', 'tool-test', null, null],
    ['login_required', { reason: 'login_required' }, '로그인 필요', 'tool-login', null, null],
    ['launched', {}, '설치됨', 'tool-test', '제한 시간 안에 답이 없었습니다.', null],
    ['command_failed', { reason: 'no_response' }, '연결 실패', 'tool-test', '명령은 끝났지만 AI가 답하지 않았습니다.', null],
    ['command_failed', { reason: 'command_failed', stderr_tail: 'bad flag\n' }, '연결 실패', 'tool-test', '명령이 오류로 끝났습니다.', 'bad flag'],
  ])('shows a test that answers %s %o', async (status, extra, text, next, reason, output) => {
    serveTools(toolsWire({ claude: installedCli('claude') }))
    const hold = apiFake.hold()
    const test = apiFake.on(PROVIDER_TEST, hold.reply)
    const w = await open()
    await line(w, 'claude').get(id('tool-test')).trigger('click')
    expect([state(w, 'claude'), isOff(w, 'claude', 'tool-test')]).toEqual(['연결 확인 중', true])
    hold.release(apiFake.ok({ status, ...extra }))
    await waitUntil(() => expect(state(w, 'claude')).toBe(text))
    expect(button(w, 'claude')).toEqual([next])
    const said = (name: string) => (line(w, 'claude').find(id(name)).exists() ? line(w, 'claude').get(id(name)).text() : null)
    expect([said('tool-error'), said('tool-output')]).toEqual([reason, output])
    expect(test.requests.map((r) => r.body)).toEqual([{ exec_type: 'cli', kind: 'claude', cli_command: 'claude -p', api_base_url: null }])
  })
})

describe('installing', () => {
  it('shows the stage the install is at, turns the other buttons off, and reads the tools again when it ends', async () => {
    const clock = fakeClock()
    serveTools(toolsWire({ git: installed('git'), claude: installedCli('claude') }))
    const start = apiFake.on(TOOLS_INSTALL, apiFake.ok(jobWire([itemWire('node'), itemWire('codex')])))
    apiFake.on(TOOLS_JOB,
      apiFake.ok(jobWire([itemWire('node', { state: 'running', stage: 'download', received: 22_500_000, total: 50_000_000 }), itemWire('codex')])),
      apiFake.ok(jobWire([itemWire('node', { state: 'running', stage: 'verify', received: 50_000_000, total: 50_000_000 }), itemWire('codex')])))
    const w = await open()
    await toggle(w, 'git')
    await line(w, 'codex').get(id('tool-install')).trigger('click')
    await waitUntil(() => expect([state(w, 'node'), state(w, 'codex')]).toEqual(['대기', '대기']))
    expect(start.requests.map((r) => r.body)).toEqual([{ tools: ['codex'], reinstall: false }])
    expect(w.find(id('tool-progress')).exists()).toBe(false)
    await clock.advance(TOOLS_POLL_MS)
    await waitUntil(() => expect(state(w, 'node')).toBe('내려받기 45%'))
    expect(line(w, 'node').get(`${id('tool-progress')} i`).attributes('style')).toContain('45%')
    expect(line(w, 'codex').find(id('tool-progress')).exists()).toBe(false)
    expect([button(w, 'node'), button(w, 'codex')]).toEqual([['tool-cancel'], []])
    expect([isOff(w, 'git', 'tool-reinstall'), isOff(w, 'git', 'tool-remove'), isOff(w, 'claude', 'tool-test')]).toEqual([true, true, true])
    await clock.advance(TOOLS_POLL_MS)
    await waitUntil(() => expect(state(w, 'node')).toBe('확인'))
    expect(w.find(id('tool-progress')).exists()).toBe(false)

    apiFake.on(TOOLS_JOB, apiFake.ok(jobWire([itemWire('node', { state: 'done', stage: 'done' }), itemWire('codex', { state: 'done', stage: 'done' })], { state: 'done', cancellable: false })))
    serveTools(toolsWire({ git: installed('git'), node: installed('node'), claude: installedCli('claude'), codex: installedCli('codex') }))
    await clock.advance(TOOLS_POLL_MS)
    await waitUntil(() => expect(state(w, 'codex')).toBe('설치됨'))
    expect(isOff(w, 'git', 'tool-reinstall')).toBe(false)
  })

  it('follows an install that was already running, and cancels it only while that is possible', async () => {
    const clock = fakeClock()
    const running = (cancellable: boolean) => jobWire([itemWire('claude', { state: 'running', stage: 'install' })], { cancellable })
    serveTools(toolsWire({}, { install: running(false) }))
    apiFake.on(TOOLS_JOB, apiFake.ok(running(true)))
    const cancel = apiFake.on(TOOLS_CANCEL, apiFake.ok(running(false)))
    const w = await open()
    expect(state(w, 'claude')).toBe('설치')
    expect(isOff(w, 'claude', 'tool-cancel')).toBe(true)
    await clock.advance(TOOLS_POLL_MS)
    await waitUntil(() => expect(isOff(w, 'claude', 'tool-cancel')).toBe(false))
    await line(w, 'claude').get(id('tool-cancel')).trigger('click')
    await waitUntil(() => expect(isOff(w, 'claude', 'tool-cancel')).toBe(true))
    expect(cancel.requests.map((r) => r.path)).toEqual(['/api/v1/system/tools/installs/job-one'])
  })

  it('follows an install without asking for the permissions again', async () => {
    const clock = fakeClock()
    const running = jobWire([itemWire('claude', { state: 'running', stage: 'install' })])
    serveTools(toolsWire({}, { install: running }))
    const job = apiFake.on(TOOLS_JOB, apiFake.ok(running))
    await open()
    const signals: string[] = []
    onTestFinished(onRequestLeaving((path) => { signals.push(path) }))
    for (let n = 1; n <= 3; n += 1) {
      await clock.advance(TOOLS_POLL_MS)
      await waitUntil(() => expect(job.requests).toHaveLength(n))
      await settle(2)
    }
    expect(signals).toEqual([])
  })

  it('reinstalls from the opened row and forgets the earlier connection test', async () => {
    const clock = fakeClock()
    serveTools(toolsWire({ claude: installedCli('claude') }))
    apiFake.on(PROVIDER_TEST, apiFake.ok({ status: 'ok' }))
    const start = apiFake.on(TOOLS_INSTALL, apiFake.ok(jobWire([itemWire('claude')])))
    apiFake.on(TOOLS_JOB, apiFake.ok(jobWire([itemWire('claude', { state: 'done', stage: 'done' })], { state: 'done' })))
    const w = await open()
    await line(w, 'claude').get(id('tool-test')).trigger('click')
    await waitUntil(() => state(w, 'claude') === '연결됨')
    await toggle(w, 'claude')
    await line(w, 'claude').get(id('tool-reinstall')).trigger('click')
    await waitUntil(() => state(w, 'claude') === '대기')
    expect(start.requests.map((r) => r.body)).toEqual([{ tools: ['claude'], reinstall: true }])
    await clock.advance(TOOLS_POLL_MS)
    await waitUntil(() => state(w, 'claude') === '설치됨')
  })

  it('shows a refused install at the tool and picks up the install that is running', async () => {
    fakeClock()
    serveTools(toolsWire(), toolsWire({}, { install: jobWire([itemWire('node', { state: 'running', stage: 'verify' })]) }))
    apiFake.on(TOOLS_INSTALL, httpError(409, { ok: false, error: 'install_busy' }))
    const w = await open()
    await line(w, 'codex').get(id('tool-install')).trigger('click')
    await waitUntil(() => state(w, 'node') === '확인')
    expect(line(w, 'codex').get(id('tool-error')).text()).toBe('다른 설치가 진행 중입니다.')
    expect(isOff(w, 'codex', 'tool-install')).toBe(true)
  })
})

describe('deleting', () => {
  it('asks once, then deletes and reads the tools again', async () => {
    serveTools(toolsWire({ codex: installedCli('codex') }))
    const remove = apiFake.on(TOOLS_REMOVE, apiFake.ok({ ok: true }))
    const w = await open()
    await toggle(w, 'codex')
    await line(w, 'codex').get(id('tool-remove')).trigger('click')
    await settle()
    expect(page.get('.ui-confirm-title').text()).toBe('Codex을(를) 삭제할까요?')
    expect(remove.requests).toHaveLength(0)
    serveTools(toolsWire())
    await page.findAll('.ui-confirm-actions button')[1]!.trigger('click')
    await waitUntil(() => state(w, 'codex') === '설치 안 됨')
    expect(remove.requests.map((r) => r.path)).toEqual(['/api/v1/system/tools/codex'])
    expect(line(w, 'codex').find(id('tool-toggle')).exists()).toBe(false)
  })
})

describe('texts', () => {
  const INSTALL_CODES = [
    'download_failed', 'checksum_mismatch', 'archive_invalid', 'test_failed', 'npm_failed', 'node_failed', 'package_manager_failed', 'manual_required',
    'unsupported_platform', 'timed_out', 'write_failed', 'install_failed', 'interrupted', 'in_use', 'unknown_tool', 'install_busy', 'install_not_found',
    'not_cancellable', 'not_managed', 'needed_by_ai_tools',
  ]
  const LOGIN_CODES = [
    'tool_missing', 'login_start_failed', 'login_timeout', 'login_failed', 'login_save_failed', 'code_incomplete', 'code_invalid', 'code_not_expected',
  ]
  const CODES = [...INSTALL_CODES, ...LOGIN_CODES]

  it.each([['ko', '도구 설치'], ['en', 'Tool installation'], ['ja', 'ツールのインストール']] as const)('has the title and a text for every error code in %s', async (locale, title) => {
    serveTools(toolsWire({ git: { state: 'failed', can_install: true, error: 'checksum_mismatch' } }))
    const w = await open(locale)
    expect(w.get('h2').text()).toBe(title)
    const text = (code: string) => i18n.global.t(`gui.settings.tools.errors.${code}`)
    expect(CODES.map(text).filter((words) => words.startsWith('gui.'))).toEqual([])
    expect(new Set(CODES.map(text)).size).toBe(CODES.length)
    expect(text('login_not_found')).toBe(text('login_failed'))
    expect(line(w, 'git').get(id('tool-error')).text()).toBe(text('checksum_mismatch'))
  })

  it('says that the tools could not be read and tries again', async () => {
    const tools = apiFake.on(TOOLS_READ, httpError(403), apiFake.ok(toolsWire()))
    const { wrapper } = await mountApp(SystemToolsSettingsView, { route: '/', stubs: { SettingsShell: { template: '<div><slot /></div>' }, SettingsIcon: true } })
    await waitUntil(() => wrapper.find(id('tools-load-error')).exists())
    await wrapper.get(`${id('tools-load-error')} button`).trigger('click')
    await waitUntil(() => wrapper.find('[data-tool="git"]').exists())
    expect(tools.requests).toHaveLength(2)
  })
})

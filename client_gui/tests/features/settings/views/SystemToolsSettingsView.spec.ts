import { DOMWrapper, type VueWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { TOOLS_POLL_MS } from '@/features/settings/systemToolsApi'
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

// System > tool installation: the state and buttons of every tool, install with progress and cancel, connection test, delete.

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
/** The action buttons of a tool, by test id. */
const actions = (w: VueWrapper, tool: string) => line(w, tool).findAll('.tx-actions button').map((b) => b.attributes('data-testid'))
const isOff = (w: VueWrapper, tool: string, button: string) => line(w, tool).get(id(button)).attributes('disabled') !== undefined

async function menuOf(w: VueWrapper, tool: string) {
  await line(w, tool).get(id('tool-more')).trigger('click')
  return page.findAll('[role="menuitem"]')
}

describe('state and buttons', () => {
  it('groups the tools and offers install for a missing or skipped one, nothing for one of the system', async () => {
    serveTools(toolsWire({ git: onSystem('git'), node: MISSING, claude: { ...MISSING, skipped: true } }))
    const w = await open()
    expect(w.findAll('[data-group]').map((g) => g.findAll('[data-tool]').map((l) => l.attributes('data-tool')))).toEqual([['git'], ['node', 'claude', 'codex', 'gemini']])
    expect(state(w, 'git')).toBe('시스템에 설치됨')
    expect(line(w, 'git').get(id('tool-version')).text()).toBe('2.47.3')
    expect(line(w, 'git').get(id('tool-path')).text()).toBe('/usr/bin/git')
    expect(actions(w, 'git')).toEqual([])
    expect([state(w, 'node'), state(w, 'claude')]).toEqual(['설치 안 됨', '건너뜀'])
    expect(actions(w, 'node')).toEqual(['tool-install'])
    expect(actions(w, 'claude')).toEqual(['tool-install'])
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

  it('offers update only when there is a newer version, and no delete for a Node.js in use', async () => {
    serveTools(toolsWire({ git: installed('git', { update_version: '2.56.1.2' }), node: installed('node', { can_remove: false }) }))
    const w = await open()
    expect(actions(w, 'git')).toEqual(['tool-more'])
    expect((await menuOf(w, 'git')).map((b) => b.attributes('data-testid'))).toEqual(['tool-update', 'tool-reinstall', 'tool-remove'])
    await line(w, 'git').get(id('tool-more')).trigger('click')
    expect((await menuOf(w, 'node')).map((b) => b.attributes('data-testid'))).toEqual(['tool-reinstall', 'tool-remove'])
    expect(page.get(id('tool-remove')).attributes('disabled')).toBeDefined()
  })

  it('shows the command for a Git that has to be installed by hand and looks again', async () => {
    const clipboard = clipboardFake()
    const command = 'sudo apt-get install -y git'
    const tools = serveTools(toolsWire({ git: { can_install: false, manual_command: command } }), toolsWire({ git: onSystem('git') }))
    const w = await open()
    expect(line(w, 'git').get(id('tool-manual-command')).text()).toBe(command)
    expect(actions(w, 'git')).toEqual(['tool-recheck'])
    await line(w, 'git').get(`${id('tool-by-hand')} button`).trigger('click')
    await waitUntil(() => expect(clipboard.writes).toEqual([command]))
    await line(w, 'git').get(id('tool-recheck')).trigger('click')
    await waitUntil(() => state(w, 'git') === '시스템에 설치됨')
    expect(tools.requests).toHaveLength(2)
  })

  it('names the package manager when the distribution is unknown', async () => {
    serveTools(toolsWire({ git: { can_install: false } }))
    const w = await open()
    expect(line(w, 'git').get(id('tool-by-hand')).text()).toBe('배포판의 패키지 관리자로 git을 설치하세요')
  })

  it.each([['manual', {}, '직접 설치해야 합니다'], ['system', onSystem('agy'), '있음']])('shows Gemini as %s without a button', async (_name, row, text) => {
    serveTools(toolsWire({ gemini: row }))
    const w = await open()
    expect(state(w, 'gemini')).toBe(text)
    expect(line(w, 'gemini').findAll('button')).toHaveLength(0)
  })

  it('shows the container note only in a container, and failed start steps in one line', async () => {
    serveTools(toolsWire({}, { in_container: true, startup_errors: ['system_paths', 'ai_providers'] }))
    const w = await open()
    expect(w.get(id('tools-permission-note')).text()).toBe('권한 확인은 AI 설정에서 바꿀 수 있습니다.')
    expect(w.get(id('tools-container-note')).text()).toBe('컨테이너를 다시 만들면 AI에 다시 로그인해야 합니다.')
    expect(w.get(id('tools-startup-errors')).text()).toBe('설치한 도구를 반영하지 못했습니다: 카드 · 채팅 명령 PATH, AI 제공자 등록')
    w.unmount()
    serveTools(toolsWire())
    const plain = await open()
    expect(plain.find(id('tools-container-note')).exists()).toBe(false)
    expect(plain.find(id('tools-startup-errors')).exists()).toBe(false)
  })
})

describe('connection test', () => {
  it('claims nothing about the login before a test, and shows the login command without a login button', async () => {
    serveTools(toolsWire({ claude: installedCli('claude'), codex: installedCli('codex', { provider: null }) }))
    const w = await open()
    expect(state(w, 'claude')).toBe('로그인 확인 안 됨')
    expect(actions(w, 'claude')).toEqual(['tool-test', 'tool-more'])
    expect(line(w, 'claude').get(id('tool-login-command')).text()).toBe('/data/tools/claude/bin/claude login')
    expect(line(w, 'claude').get(id('tool-login')).text()).toContain('서버를 실행하는 계정으로 실행하세요')
    expect(isOff(w, 'codex', 'tool-test')).toBe(true)
    expect(line(w, 'codex').get(id('tool-origin')).text()).toContain('AI 제공자에 등록되지 않음')
  })

  it.each([
    ['ok', {}, '연결됨', null],
    ['login_required', { reason: 'login_required' }, '로그인 필요', null],
    ['launched', {}, '로그인 확인 안 됨', '제한 시간 안에 답이 없었습니다.'],
    ['command_failed', { reason: 'no_response' }, '연결 실패', '명령은 끝났지만 AI가 답하지 않았습니다.'],
    ['command_failed', { reason: 'command_failed', stderr_tail: 'bad flag\n' }, '연결 실패', '명령이 오류로 끝났습니다. bad flag'],
  ])('shows a test that answers %s %o', async (status, extra, text, reason) => {
    serveTools(toolsWire({ claude: installedCli('claude') }))
    const test = apiFake.on(PROVIDER_TEST, apiFake.ok({ status, ...extra }))
    const w = await open()
    await line(w, 'claude').get(id('tool-test')).trigger('click')
    await waitUntil(() => expect(isOff(w, 'claude', 'tool-test')).toBe(false))
    expect(state(w, 'claude')).toBe(text)
    expect(line(w, 'claude').find(id('tool-error')).exists() ? line(w, 'claude').get(id('tool-error')).text() : null).toBe(reason)
    expect(test.requests.map((r) => r.body)).toEqual([{ exec_type: 'cli', kind: 'claude', cli_command: 'claude -p', api_base_url: null }])
  })
})

describe('installing', () => {
  it('follows the install, turns the other buttons off, and reads the tools again when it ends', async () => {
    const clock = fakeClock()
    serveTools(toolsWire({ git: installed('git'), claude: installedCli('claude') }))
    const start = apiFake.on(TOOLS_INSTALL, apiFake.ok(jobWire([itemWire('node'), itemWire('codex')])))
    apiFake.on(TOOLS_JOB, apiFake.ok(jobWire([itemWire('node', { state: 'running', stage: 'download', received: 25_000_000, total: 50_000_000 }), itemWire('codex')])))
    const w = await open()
    await line(w, 'codex').get(id('tool-install')).trigger('click')
    await waitUntil(() => line(w, 'codex').find(id('tool-progress')).exists())
    expect(start.requests.map((r) => r.body)).toEqual([{ tools: ['codex'], reinstall: false }])
    await clock.advance(TOOLS_POLL_MS)
    await waitUntil(() => expect(line(w, 'node').get(id('tool-progress')).text()).toContain('25MB / 50MB'))
    expect(line(w, 'node').findAll('.tx-steps span').map((s) => s.text())).toEqual(['✓ 대기', '내려받기', '확인', '풀기', '시험', '완료'])
    expect(line(w, 'codex').findAll('.tx-steps span').map((s) => s.text())).toEqual(['대기', '설치', '시험', '완료'])
    expect([actions(w, 'node'), actions(w, 'codex')]).toEqual([['tool-cancel'], []])
    expect([isOff(w, 'git', 'tool-more'), isOff(w, 'claude', 'tool-test'), isOff(w, 'claude', 'tool-more')]).toEqual([true, true, true])

    apiFake.on(TOOLS_JOB, apiFake.ok(jobWire([itemWire('node', { state: 'done', stage: 'done' }), itemWire('codex', { state: 'done', stage: 'done' })], { state: 'done', cancellable: false })))
    serveTools(toolsWire({ git: installed('git'), node: installed('node'), claude: installedCli('claude'), codex: installedCli('codex') }))
    await clock.advance(TOOLS_POLL_MS)
    await waitUntil(() => expect(state(w, 'codex')).toBe('로그인 확인 안 됨'))
    expect(isOff(w, 'git', 'tool-more')).toBe(false)
  })

  it('follows an install that was already running, and cancels it only while that is possible', async () => {
    const clock = fakeClock()
    const running = (cancellable: boolean) => jobWire([itemWire('claude', { state: 'running', stage: 'install' })], { cancellable })
    serveTools(toolsWire({}, { install: running(false) }))
    apiFake.on(TOOLS_JOB, apiFake.ok(running(true)))
    const cancel = apiFake.on(TOOLS_CANCEL, apiFake.ok(running(false)))
    const w = await open()
    expect(state(w, 'claude')).toBe('설치 중')
    expect(isOff(w, 'claude', 'tool-cancel')).toBe(true)
    await clock.advance(TOOLS_POLL_MS)
    await waitUntil(() => expect(isOff(w, 'claude', 'tool-cancel')).toBe(false))
    await line(w, 'claude').get(id('tool-cancel')).trigger('click')
    await waitUntil(() => expect(isOff(w, 'claude', 'tool-cancel')).toBe(true))
    expect(cancel.requests.map((r) => r.path)).toEqual(['/api/v1/system/tools/installs/job-one'])
  })

  it('reinstalls from the menu and forgets the earlier connection test', async () => {
    const clock = fakeClock()
    serveTools(toolsWire({ claude: installedCli('claude') }))
    apiFake.on(PROVIDER_TEST, apiFake.ok({ status: 'ok' }))
    const start = apiFake.on(TOOLS_INSTALL, apiFake.ok(jobWire([itemWire('claude')])))
    apiFake.on(TOOLS_JOB, apiFake.ok(jobWire([itemWire('claude', { state: 'done', stage: 'done' })], { state: 'done' })))
    const w = await open()
    await line(w, 'claude').get(id('tool-test')).trigger('click')
    await waitUntil(() => state(w, 'claude') === '연결됨')
    await menuOf(w, 'claude')
    await page.get(id('tool-reinstall')).trigger('click')
    await waitUntil(() => state(w, 'claude') === '설치 중')
    expect(start.requests.map((r) => r.body)).toEqual([{ tools: ['claude'], reinstall: true }])
    await clock.advance(TOOLS_POLL_MS)
    await waitUntil(() => state(w, 'claude') === '로그인 확인 안 됨')
  })

  it('shows a refused install at the tool and picks up the install that is running', async () => {
    fakeClock()
    serveTools(toolsWire(), toolsWire({}, { install: jobWire([itemWire('node', { state: 'running', stage: 'verify' })]) }))
    apiFake.on(TOOLS_INSTALL, httpError(409, { ok: false, error: 'install_busy' }))
    const w = await open()
    await line(w, 'codex').get(id('tool-install')).trigger('click')
    await waitUntil(() => state(w, 'node') === '설치 중')
    expect(line(w, 'codex').get(id('tool-error')).text()).toBe('다른 설치가 진행 중입니다.')
    expect(isOff(w, 'codex', 'tool-install')).toBe(true)
  })
})

describe('deleting', () => {
  it('asks once, then deletes and reads the tools again', async () => {
    serveTools(toolsWire({ codex: installedCli('codex') }))
    const remove = apiFake.on(TOOLS_REMOVE, apiFake.ok({ ok: true }))
    const w = await open()
    await menuOf(w, 'codex')
    await page.get(id('tool-remove')).trigger('click')
    await settle()
    expect(page.get('.ui-confirm-title').text()).toBe('Codex을(를) 삭제할까요?')
    expect(remove.requests).toHaveLength(0)
    serveTools(toolsWire())
    await page.findAll('.ui-confirm-actions button')[1]!.trigger('click')
    await waitUntil(() => state(w, 'codex') === '설치 안 됨')
    expect(remove.requests.map((r) => r.path)).toEqual(['/api/v1/system/tools/codex'])
  })
})

describe('texts', () => {
  const CODES = [
    'download_failed', 'checksum_mismatch', 'archive_invalid', 'test_failed', 'npm_failed', 'node_failed', 'package_manager_failed', 'manual_required',
    'unsupported_platform', 'timed_out', 'write_failed', 'install_failed', 'interrupted', 'in_use', 'unknown_tool', 'install_busy', 'install_not_found',
    'not_cancellable', 'not_managed', 'needed_by_ai_tools',
  ]

  it.each([['ko', '도구 설치'], ['en', 'Tool installation'], ['ja', 'ツールのインストール']] as const)('has the title and a text for every error code in %s', async (locale, title) => {
    serveTools(toolsWire({ git: { state: 'failed', can_install: true, error: 'checksum_mismatch' } }))
    const w = await open(locale)
    expect(w.get('h2').text()).toBe(title)
    const texts = CODES.map((code) => i18n.global.t(`gui.settings.tools.errors.${code}`))
    expect(texts.filter((text) => text.startsWith('gui.'))).toEqual([])
    expect(new Set(texts).size).toBe(CODES.length)
    expect(line(w, 'git').get(id('tool-error')).text()).toBe(texts[1])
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

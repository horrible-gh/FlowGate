import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it, onTestFinished } from 'vitest'
import i18n from '@shared/i18n'
import { onRequestLeaving } from '@shared/permissions/requestSignal'
import { TOOLS_POLL_MS } from '@/features/settings/systemToolsApi'
import { LOGIN_TOOLS, forgetTool } from '@/features/settings/toolLogin'
import SystemToolsSettingsView from '@/features/settings/views/SystemToolsSettingsView.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import {
  MISSING, PROVIDER_TEST, TOOLS_JOB, TOOLS_READ,
  guided, installed, installedCli, itemWire, jobWire, onSystem, serveTools, toolsWire,
} from '@testkit/seed/features/settings/views/toolsReplies'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// System > tool installation: one list with the state and the one button of every tool, what an opened row offers,
// the connection test and the texts. Installing and deleting, the login windows and the guide window have specs of their own.

const ALL = ['git', 'node', 'claude', 'codex', 'gemini', 'excel', 'libreoffice', 'browser']

const id = (name: string) => `[data-testid="${name}"]`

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
    expect(w.findAll('[data-tool]').map((l) => l.attributes('data-tool'))).toEqual(ALL)
    expect(ALL.map((tool) => line(w, tool).get('strong').text())).toEqual(['Git', 'Node.js', 'Claude', 'Codex', 'Gemini', '엑셀', 'LibreOffice', '브라우저'])
    expect(w.find('table').exists()).toBe(false)
    const none = '설치 안 됨'
    expect(ALL.map((tool) => state(w, tool))).toEqual(['설치됨', none, '건너뜀', '설치됨', none, none, none, none])
    const add = ['tool-install']
    expect(ALL.map((tool) => button(w, tool))).toEqual([[], add, add, ['tool-test'], add, add, add, add])
    expect(line(w, 'git').get(id('tool-version')).text()).toBe('2.47.3')
    expect(w.find(id('tool-path')).exists()).toBe(false)
  })

  it('gives the size of the browser before it is installed only, and no version of Excel and the browser', async () => {
    const versions = (w: VueWrapper) => ['excel', 'libreoffice', 'browser'].map((tool) => line(w, tool).get(id('tool-version')).text())
    serveTools(toolsWire())
    expect(versions(await open())).toEqual(['', '', '약 700MB'])
    serveTools(toolsWire({ excel: installed('excel'), libreoffice: onSystem('soffice', { version: '25.2.3' }), browser: installed('browser') }))
    expect(versions(await open())).toEqual(['', '25.2.3', ''])
    serveTools(toolsWire({ browser: guided('unsupported') }))
    expect(versions(await open())).toEqual(['', '', ''])
  })

  it('leaves out the former headings, notes and login command, also in a container', async () => {
    serveTools(toolsWire({ git: guided('by_hand'), claude: installedCli('claude'), codex: installedCli('codex'), browser: guided('unsupported') }, { in_container: true }))
    const w = await open()
    for (const tool of ['claude', 'codex']) await toggle(w, tool)
    for (const text of ['있음', '직접 설치', '다시 확인', '패키지 관리자', '배포본이 없습니다', '필수', 'AI 도구', '시스템에 설치됨', '로그인 확인 안 됨', '컨테이너', '서버를 실행하는 계정', 'claude login']) {
      expect(w.text(), text).not.toContain(text)
    }
    expect(w.find('[aria-haspopup]').exists()).toBe(false)
  })

  it('opens an installed tool only, and closes it again', async () => {
    serveTools(toolsWire({ git: onSystem('git'), claude: installedCli('claude'), gemini: { ...onSystem('agy'), provider: null }, excel: installed('excel'), libreoffice: onSystem('soffice') }))
    const w = await open()
    expect(ALL.filter((tool) => line(w, tool).find(id('tool-toggle')).exists())).toEqual(['git', 'claude', 'gemini', 'excel', 'libreoffice'])
    expect([state(w, 'gemini'), button(w, 'gemini')]).toEqual(['설치됨', ['tool-test']])
    expect(line(w, 'gemini').get(id('tool-unregistered')).text()).toBe('AI 제공자에 등록되지 않음')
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
      gemini: installedCli('gemini'), excel: installed('excel'), libreoffice: onSystem('soffice'), browser: installed('browser'),
    }))
    const w = await open()
    for (const tool of ALL) await toggle(w, tool)
    expect(['gemini', 'excel', 'libreoffice', 'browser'].map((tool) => foot(w, tool))).toEqual([
      ['tool-login', 'tool-reinstall', 'tool-remove'], ['tool-reinstall', 'tool-remove'], [], ['tool-reinstall', 'tool-remove'],
    ])
    expect(line(w, 'excel').get(id('tool-path')).text()).toBe('/data/tools/excel/bin/excel')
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

  it.each([
    ['needs_node', null, 'Node.js 필요', [], null],
    ['needs_node', 'node_failed', 'Node.js 필요', [], null],
    ['needs_admin', null, '설치 안 됨', ['tool-guide'], null],
    ['needs_admin', 'system_packages_required', '설치 실패', ['tool-guide'], '시스템 라이브러리가 필요합니다.'],
    ['needs_admin', 'manual_required', '설치 실패', ['tool-guide'], '직접 설치해야 합니다.'],
    ['needs_admin', 'unsupported_platform', '설치 실패', ['tool-guide'], '이 서버에는 자동으로 설치할 수 없습니다.'],
    ['by_hand', null, '설치 안 됨', ['tool-guide'], null],
    ['by_hand', 'test_failed', '설치 실패', ['tool-guide'], '설치한 프로그램이 실행되지 않습니다.'],
    ['by_hand', 'manual_required', '설치 실패', ['tool-guide'], '직접 설치해야 합니다.'],
    ['by_hand', 'unsupported_platform', '설치 실패', ['tool-guide'], '이 서버에는 자동으로 설치할 수 없습니다.'],
    ['unsupported', null, '미지원', ['tool-guide'], null],
    ['unsupported', 'system_packages_required', '미지원', ['tool-guide'], null],
  ])('shows a tool with the guide %s and the failure %s', async (reason, error, text, buttons, said) => {
    serveTools(toolsWire({ codex: guided(reason, {}, { state: error ? 'failed' : 'missing', error, skipped: true }) }))
    const w = await open()
    expect([state(w, 'codex'), button(w, 'codex')]).toEqual([text, buttons])
    const shown = line(w, 'codex').find(id('tool-error'))
    expect(shown.exists() ? shown.text() : null).toBe(said)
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

describe('following an install', () => {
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
})

describe('texts', () => {
  const INSTALL_CODES = [
    'download_failed', 'checksum_mismatch', 'archive_invalid', 'test_failed', 'npm_failed', 'pip_failed', 'node_failed', 'package_manager_failed',
    'manual_required', 'unsupported_platform', 'system_packages_required', 'timed_out', 'write_failed', 'install_failed', 'interrupted', 'in_use', 'unknown_tool', 'install_busy', 'install_not_found',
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
